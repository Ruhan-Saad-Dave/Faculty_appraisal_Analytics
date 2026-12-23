import { useEffect, useState } from 'react'
import AnalyticsLogin from './pages/AnalyticsLogin'
import ResearchAnalyticsDashboard from './pages/ResearchAnalyticsDashboard'
import AnalyticsSupportChat from './components/AnalyticsSupportChat'
import { hrAnalyticsApi } from './services/hrAnalyticsApi'
import { consumeKeycloakCallbackIfPresent } from './services/ssoService'
import './App.css'

function consumePortalHandoffToken() {
  // 1. Preferred: URL hash fragment (#token=...) — never sent to server or Nginx access logs
  const rawHash = (window.location.hash || '').replace(/^#/, '')
  if (rawHash) {
    const hashParams = new URLSearchParams(rawHash)
    const hashToken = hashParams.get('token')
    if (hashToken) {
      localStorage.setItem('access_token', hashToken.trim())
      hashParams.delete('token')
      const remainingHash = hashParams.toString()
      const cleanUrl = window.location.pathname + window.location.search + (remainingHash ? `#${remainingHash}` : '')
      window.history.replaceState({}, '', cleanUrl)
      return true
    }
  }

  // 2. Legacy backward-compatible fallback (?token=...)
  const params = new URLSearchParams(window.location.search)
  const queryToken = params.get('token')
  if (queryToken) {
    localStorage.setItem('access_token', queryToken.trim())
    params.delete('token')
    const cleanUrl = window.location.pathname + (params.toString() ? `?${params}` : '') + window.location.hash
    window.history.replaceState({}, '', cleanUrl)
    return true
  }

  return false
}

function App() {
  const [authState, setAuthState] = useState({
    checked: false,
    authenticated: false,
    profile: null,
    authError: '',
  })

  useEffect(() => {
    let cancelled = false

    async function initAuth() {
      let authError = ''
      const hadHandoff = consumePortalHandoffToken()

      try {
        await consumeKeycloakCallbackIfPresent()
      } catch (err) {
        authError = err.message || 'SSO login failed.'
      }

      try {
        const me = await hrAnalyticsApi.me()
        if (cancelled) return
        let saved = {}
        try { saved = JSON.parse(localStorage.getItem('analytics_profile') || '{}') } catch {}
        const merged = { ...saved, ...me }
        localStorage.setItem('analytics_profile', JSON.stringify(merged))
        setAuthState({ checked: true, authenticated: true, profile: merged, authError: '' })
      } catch (err) {
        if (cancelled) return
        // If a handed-off or SSO token was explicitly rejected with 403 (role policy disabled), show the exact reason
        if (err?.status === 403) {
          hrAnalyticsApi.logout()
          authError = err.message || 'Your role does not currently have Analytics Portal access.'
        } else if (hadHandoff && err?.status === 401) {
          hrAnalyticsApi.logout()
          authError = 'Session handoff token expired or invalid. Please sign in again.'
        }
        setAuthState({ checked: true, authenticated: false, profile: null, authError })
      }
    }

    initAuth()
    return () => { cancelled = true }
  }, [])

  function handleLogin(profile) {
    setAuthState({ checked: true, authenticated: true, profile, authError: '' })
  }

  function handleLogout() {
    hrAnalyticsApi.logout()
    setAuthState({ checked: true, authenticated: false, profile: null, authError: '' })
  }

  if (!authState.checked) {
    return (
      <div style={{
        minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center',
        background: 'var(--bg)', color: 'var(--text-2)', fontSize: 13,
      }}>
        Verifying session…
      </div>
    )
  }

  if (!authState.authenticated) {
    return <AnalyticsLogin onLogin={handleLogin} initialError={authState.authError} />
  }

  return (
    <>
      <ResearchAnalyticsDashboard user={authState.profile} onLogout={handleLogout} />
      <AnalyticsSupportChat user={authState.profile} />
    </>
  )
}

export default App
