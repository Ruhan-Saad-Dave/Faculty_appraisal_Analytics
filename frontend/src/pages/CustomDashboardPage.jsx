import { useCallback, useEffect, useRef, useState } from 'react'
import {
  customAnalyticsApi,
  getSavedAnalyticsByokSession,
  saveAnalyticsByokSession,
} from '../services/customAnalyticsApi'
import CustomWidgetRenderer from '../components/custom-analytics/CustomWidgetRenderer'
import ChartBuilderModal from '../components/custom-analytics/ChartBuilderModal'

const DEFAULT_AI_ERROR =
  'Something went wrong while processing your AI request. Please try again or contact the administrator.'

export default function CustomDashboardPage() {
  const [metadata, setMetadata] = useState(null)
  const [widgets, setWidgets] = useState([])
  const [accessScope, setAccessScope] = useState(null)
  const [globalYear, setGlobalYear] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const [builderOpen, setBuilderOpen] = useState(false)
  const [editingWidget, setEditingWidget] = useState(null)
  const [initialTemplate, setInitialTemplate] = useState(null)

  // AI Chart Co-Pilot state (Local LLM VM + Zero-Persistence Session BYOK + Per-User Cross-Device Sync)
  const [llmStatus, setLlmStatus] = useState(null)
  const [aiPrompt, setAiPrompt] = useState('')
  const [aiLoading, setAiLoading] = useState(false)
  const [aiError, setAiError] = useState('')
  const [aiMessages, setAiMessages] = useState([])
  const [aiDraft, setAiDraft] = useState(null)
  const [aiChatExpanded, setAiChatExpanded] = useState(false)
  const [savedAiSessions, setSavedAiSessions] = useState([])
  const [activeAiSessionId, setActiveAiSessionId] = useState('')
  const [loadingAiSession, setLoadingAiSession] = useState(false)
  const aiChatEndRef = useRef(null)

  // Session-only BYOK drawer state (stored ONLY in sessionStorage; cleared on tab close/logout)
  const savedByok = getSavedAnalyticsByokSession()
  const [byokOpen, setByokOpen] = useState(false)
  const [byokProvider, setByokProvider] = useState(savedByok?.provider || 'gemini')
  const [byokKey, setByokKey] = useState(savedByok?.apiKey || '')
  const [byokModel, setByokModel] = useState(savedByok?.model || '')
  const [byokVerified, setByokVerified] = useState(Boolean(savedByok?.verified))
  const [byokChecking, setByokChecking] = useState(false)
  const [byokMsg, setByokMsg] = useState('')

  const AI_EXAMPLES = [
    'Build a chart of faculty performance',
    'Average final percentage by school as a horizontal bar for 2026-2027',
    'Plot multi-year average score trend as a line chart',
    'Show research outputs by category as a donut chart',
  ]

  const loadAll = useCallback(async (yr = globalYear) => {
    setLoading(true)
    setError('')
    try {
      const [metaRes, widRes, llmRes, sessRes] = await Promise.all([
        customAnalyticsApi.getMetadata(),
        customAnalyticsApi.listWidgets(yr),
        customAnalyticsApi.getLlmStatus().catch(() => null),
        customAnalyticsApi.listAiSessions().catch(() => null),
      ])
      setMetadata(metaRes)
      setWidgets(widRes.widgets || [])
      setAccessScope(widRes.access_scope || metaRes.access_scope || null)
      if (llmRes) setLlmStatus(llmRes)
      if (sessRes && Array.isArray(sessRes.sessions)) {
        setSavedAiSessions(sessRes.sessions)
      }
    } catch (err) {
      setError(err.message || 'Unable to load Custom Dashboard.')
    } finally {
      setLoading(false)
    }
  }, [globalYear])

  useEffect(() => {
    loadAll(globalYear)
  }, [globalYear, loadAll])

  // Background check every 45s so AI chart builder unlocks automatically when Local LLM comes online
  useEffect(() => {
    let active = true
    const poll = setInterval(() => {
      customAnalyticsApi.getLlmStatus()
        .then((res) => { if (active && res) setLlmStatus(res) })
        .catch(() => { if (active) setLlmStatus({ available: false, reason: 'AI features are not available right now.' }) })
    }, 45000)
    return () => { active = false; clearInterval(poll) }
  }, [])

  const llmAvailable = Boolean(llmStatus?.available)
  const byokAllowed = Boolean(llmStatus?.byok_allowed)
  const byokReady = !llmAvailable && byokAllowed && Boolean(byokKey.trim())
  const aiReady = llmAvailable || byokReady
  const aiUserTurns = aiMessages.filter((m) => m.role === 'user').length
  const maxAiTurnsReached = aiUserTurns >= 10
  const byokProviders = llmStatus?.byok_providers || [
    { key: 'gemini', label: 'Google Gemini', default_model: 'gemini-2.5-flash' },
    { key: 'openai', label: 'OpenAI', default_model: 'gpt-4o-mini' },
    { key: 'groq', label: 'Groq', default_model: 'llama-3.3-70b-versatile' },
    { key: 'openrouter', label: 'OpenRouter', default_model: 'qwen/qwen-2.5-14b-instruct' },
  ]

  useEffect(() => {
    if (aiMessages.length > 0) {
      aiChatEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
    }
  }, [aiMessages, aiLoading])

  function flashNotice(msg) {
    setNotice(msg)
    setTimeout(() => setNotice(''), 3500)
  }

  function openNewBuilder(template = null) {
    setEditingWidget(null)
    setInitialTemplate(template)
    setBuilderOpen(true)
  }

  function openEditBuilder(widget) {
    setEditingWidget(widget)
    setInitialTemplate(null)
    setBuilderOpen(true)
  }

  function handleSaved(savedWidget, wasEdit) {
    setWidgets((prev) => {
      if (wasEdit) return prev.map((w) => (w.id === savedWidget.id ? savedWidget : w))
      return [...prev, savedWidget]
    })
    flashNotice(wasEdit ? `Updated "${savedWidget.title}"` : `Pinned "${savedWidget.title}" to Custom Dashboard`)
  }

  async function handleQuickPinTemplate(tpl) {
    setError('')
    try {
      const canShared = Boolean(metadata?.permissions?.can_publish_shared)
      const created = await customAnalyticsApi.createWidget({
        title: tpl.title,
        description: tpl.description,
        spec: tpl.spec,
        visibility: canShared ? 'shared' : 'private',
        layout_width: tpl.layout_width || 'half',
        is_pinned: true,
      })
      setWidgets((prev) => [...prev, created])
      flashNotice(`Pinned "${created.title}" to Custom Dashboard`)
    } catch (err) {
      setError(err.message || 'Failed to pin template.')
    }
  }

  async function handleToggleWidth(widget) {
    const nextWidth = widget.layout_width === 'full' ? 'half' : 'full'
    try {
      const updated = await customAnalyticsApi.updateWidget(widget.id, { layout_width: nextWidth })
      setWidgets((prev) => prev.map((w) => (w.id === widget.id ? updated : w)))
    } catch (err) {
      setError(err.message || 'Failed to resize widget.')
    }
  }

  async function handleMove(index, delta) {
    const targetIdx = index + delta
    if (targetIdx < 0 || targetIdx >= widgets.length) return
    const next = [...widgets]
    const [moved] = next.splice(index, 1)
    next.splice(targetIdx, 0, moved)
    setWidgets(next)
    try {
      await customAnalyticsApi.reorderWidgets(next.map((w) => w.id))
    } catch (err) {
      setError(err.message || 'Failed to save widget order.')
      loadAll(globalYear)
    }
  }

  async function handleVerifyByok(e) {
    e.preventDefault()
    setByokMsg('')
    if (!byokKey.trim()) {
      setByokMsg('Enter an API key first.')
      return
    }
    setByokChecking(true)
    try {
      const res = await customAnalyticsApi.verifyByok({
        provider: byokProvider,
        apiKey: byokKey.trim(),
        model: byokModel.trim(),
      })
      setByokVerified(Boolean(res?.valid))
      setByokMsg(res?.message || (res?.valid ? 'Connected!' : 'API key rejected.'))
      if (res?.valid) {
        saveAnalyticsByokSession({
          provider: byokProvider,
          apiKey: byokKey.trim(),
          model: byokModel.trim(),
          verified: true,
        })
        setByokOpen(false)
        flashNotice('Personal API key connected for this browser tab session.')
      }
    } catch (err) {
      setByokVerified(false)
      setByokMsg(err.message || DEFAULT_AI_ERROR)
    } finally {
      setByokChecking(false)
    }
  }

  function handleClearByok() {
    setByokKey('')
    setByokModel('')
    setByokVerified(false)
    setByokMsg('')
    saveAnalyticsByokSession(null)
  }

  async function refreshSavedAiSessions() {
    try {
      const res = await customAnalyticsApi.listAiSessions()
      if (Array.isArray(res?.sessions)) setSavedAiSessions(res.sessions)
    } catch {}
  }

  async function handleSelectAiSession(sessionId) {
    if (!sessionId) {
      handleResetAiChat()
      return
    }
    setLoadingAiSession(true)
    setAiError('')
    try {
      const data = await customAnalyticsApi.getAiSession(sessionId)
      setActiveAiSessionId(data.id || sessionId)
      setAiMessages(Array.isArray(data.messages) ? data.messages : [])
      setAiDraft(data.latest_result || null)
      setAiChatExpanded(true)
      setAiPrompt('')
    } catch (err) {
      setAiError(err.message || DEFAULT_AI_ERROR)
    } finally {
      setLoadingAiSession(false)
    }
  }

  async function handleDeleteActiveAiSession() {
    if (!activeAiSessionId) return
    setAiError('')
    try {
      await customAnalyticsApi.deleteAiSession(activeAiSessionId)
      handleResetAiChat()
      await refreshSavedAiSessions()
    } catch (err) {
      setAiError(err.message || DEFAULT_AI_ERROR)
    }
  }

  function handleResetAiChat() {
    setActiveAiSessionId('')
    setAiMessages([])
    setAiDraft(null)
    setAiPrompt('')
    setAiError('')
  }

  async function sendAiChartTurn({ forceGenerate = false, promptOverride = null } = {}) {
    setAiError('')
    if (!aiReady) {
      setAiError('AI features are not available right now.')
      return
    }
    if (maxAiTurnsReached) {
      setAiError('This conversation reached the 10-turn limit. Click "Reset Chat" to start a new chart.')
      return
    }
    const rawText = promptOverride !== null ? promptOverride : aiPrompt
    const trimmed = rawText.trim()
    if (!trimmed && !forceGenerate) {
      setAiError('Describe the chart you want to create (e.g., "Average final % by school").')
      return
    }
    const outgoingText = trimmed || 'Generate the final chart preview now based on our conversation.'
    const historyPayload = aiMessages.map((m) => ({ role: m.role, content: m.content }))

    setAiChatExpanded(true)
    setAiMessages((prev) => [...prev, { role: 'user', content: outgoingText }])
    if (promptOverride === null) setAiPrompt('')
    setAiLoading(true)
    try {
      const res = await customAnalyticsApi.aiDraftChart({
        prompt: outgoingText,
        conversationHistory: historyPayload,
        currentDraft: aiDraft?.spec ? {
          title: aiDraft.title,
          description: aiDraft.description,
          layout_width: aiDraft.layout_width,
          spec: aiDraft.spec,
        } : null,
        sessionId: activeAiSessionId || null,
        forceGenerate,
        byok: byokReady
          ? { provider: byokProvider, apiKey: byokKey.trim(), model: byokModel.trim() }
          : null,
      })

      if (res?.session_id) {
        setActiveAiSessionId(res.session_id)
        refreshSavedAiSessions()
      }

      setAiDraft((prev) => ({
        ...res,
        spec: res.spec || prev?.spec || null,
        preview: res.preview || prev?.preview || null,
        overview: res.overview || prev?.overview || null,
        title: res.title || prev?.title || '',
        description: res.description !== undefined ? res.description : (prev?.description || ''),
      }))
      setAiMessages((prev) => [
        ...prev,
        {
          role: 'assistant',
          content: res.assistant_message || 'Updated your chart blueprint.',
          status: res.status || 'ready',
          questions: Array.isArray(res.clarifying_questions) ? res.clarifying_questions : [],
        },
      ])
    } catch (err) {
      setAiError(err.message || DEFAULT_AI_ERROR)
    } finally {
      setAiLoading(false)
    }
  }

  async function handleAiPromptSubmit(e) {
    e.preventDefault()
    await sendAiChartTurn({ forceGenerate: false })
  }

  async function handlePinAiDraft() {
    if (!aiDraft?.spec) return
    setError('')
    try {
      const canShared = Boolean(metadata?.permissions?.can_publish_shared)
      const created = await customAnalyticsApi.createWidget({
        title: aiDraft.title || 'AI Custom Chart',
        description: aiDraft.description || '',
        spec: aiDraft.spec,
        visibility: canShared ? 'shared' : 'private',
        layout_width: aiDraft.layout_width || 'half',
        is_pinned: true,
      })
      setWidgets((prev) => [...prev, created])
      handleResetAiChat()
      flashNotice(`Pinned AI chart "${created.title}" to Custom Dashboard`)
    } catch (err) {
      setAiError(err.message || DEFAULT_AI_ERROR)
    }
  }

  async function handleDelete(widget) {
    if (!window.confirm(`Delete custom graph "${widget.title}"?`)) return
    try {
      await customAnalyticsApi.deleteWidget(widget.id)
      setWidgets((prev) => prev.filter((w) => w.id !== widget.id))
      flashNotice(`Deleted "${widget.title}"`)
    } catch (err) {
      setError(err.message || 'Failed to delete widget.')
    }
  }

  const years = metadata?.filter_options?.academic_years || []
  const templates = metadata?.templates || []

  return (
    <main style={{ flex: 1, overflowY: 'auto', padding: '24px 28px', color: 'var(--text-1)' }}>
      {/* Header */}
      <div style={{
        display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start',
        flexWrap: 'wrap', gap: 14, marginBottom: 20,
      }}>
        <div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 4 }}>
            <span style={{ fontSize: 11, fontWeight: 700, textTransform: 'uppercase', letterSpacing: 1, color: '#22d3ee' }}>
              PowerBI-Lite Custom Studio · Live Scoped Queries
            </span>
            {accessScope?.scope && accessScope.scope !== 'all' && (
              <span style={{
                fontSize: 10.5, fontWeight: 700, color: '#fcd34d',
                background: 'rgba(245,158,11,0.15)', border: '1px solid rgba(245,158,11,0.35)',
                padding: '2px 8px', borderRadius: 999,
              }}>
                Scope: {accessScope.scope_label || accessScope.scope}
              </span>
            )}
          </div>
          <h1 style={{ fontSize: 22, fontWeight: 800, color: 'var(--text-1)', marginBottom: 4 }}>
            Custom Analytics Dashboard
          </h1>
          <p style={{ fontSize: 12.5, color: 'var(--text-2)' }}>
            Build, customize, and pin interactive graphs across Teaching, Dynamic Forms, Non-Teaching, and Research datasets.
          </p>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <select
            aria-label="Global Academic Year Override"
            value={globalYear}
            onChange={(e) => setGlobalYear(e.target.value)}
            style={{
              padding: '8px 11px', borderRadius: 8, fontSize: 12, color: 'var(--text-1)',
              background: 'var(--surface-2)', border: '1px solid var(--border-2)', outline: 'none',
            }}
          >
            <option value="">Each Chart&apos;s Saved Year</option>
            {years.map((y) => (
              <option key={y} value={y}>Override: AY {y}</option>
            ))}
          </select>

          <button
            type="button"
            onClick={() => loadAll(globalYear)}
            disabled={loading}
            style={{
              padding: '8px 13px', borderRadius: 8, fontSize: 12, fontWeight: 600,
              background: 'var(--surface-2)', border: '1px solid var(--border-2)', color: 'var(--text-1)',
              cursor: 'pointer',
            }}
          >
            {loading ? 'Refreshing…' : '↻ Refresh'}
          </button>

          <button
            type="button"
            onClick={() => openNewBuilder(null)}
            style={{
              padding: '8px 16px', borderRadius: 9, border: 'none', fontSize: 12.5, fontWeight: 700,
              background: 'linear-gradient(135deg, #06b6d4, #6366f1)', color: '#fff',
              cursor: 'pointer', boxShadow: '0 6px 20px rgba(99,102,241,0.35)',
            }}
          >
            + New Custom Graph
          </button>
        </div>
      </div>

      {notice && (
        <div style={{
          marginBottom: 14, padding: '10px 14px', borderRadius: 9, fontSize: 12.5,
          background: 'rgba(34,197,94,0.12)', border: '1px solid rgba(34,197,94,0.35)', color: '#86efac',
        }}>
          ✓ {notice}
        </div>
      )}

      {error && (
        <div style={{
          marginBottom: 14, padding: '10px 14px', borderRadius: 9, fontSize: 12.5,
          background: 'var(--red-dim)', border: '1px solid rgba(239,68,68,0.35)', color: '#fca5a5',
        }}>
          {error}
        </div>
      )}

      {/* Conversational AI Chart Co-Pilot (Local LLM VM + Zero-Persistence BYOK) */}
      <section style={{
        marginBottom: 20, padding: '16px 18px', borderRadius: 14,
        background: aiReady
          ? 'linear-gradient(135deg, rgba(99,102,241,0.11), rgba(6,182,212,0.08))'
          : 'rgba(15,23,42,0.55)',
        border: aiReady
          ? '1px solid rgba(129,140,248,0.34)'
          : '1px solid rgba(148,163,184,0.2)',
      }}>
        {/* Top Bar */}
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 10 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <span style={{ fontSize: 13, fontWeight: 800, color: aiReady ? '#e0e7ff' : 'var(--text-2)' }}>
              ✨ AI Chart Co-Pilot
            </span>
            <span style={{
              fontSize: 10, fontWeight: 700, padding: '2px 8px', borderRadius: 999,
              background: llmAvailable
                ? 'rgba(34,197,94,0.18)'
                : byokReady
                  ? 'rgba(56,189,248,0.18)'
                  : 'rgba(245,158,11,0.15)',
              color: llmAvailable ? '#86efac' : byokReady ? '#7dd3fc' : '#fcd34d',
              border: `1px solid ${llmAvailable ? 'rgba(34,197,94,0.4)' : byokReady ? 'rgba(56,189,248,0.4)' : 'rgba(245,158,11,0.35)'}`,
            }}>
              {llmAvailable
                ? (llmStatus?.mode_label || 'Local LLM Online')
                : byokReady
                  ? `Session BYOK · ${byokProvider.toUpperCase()}`
                  : 'Local LLM Offline'}
            </span>
            {aiMessages.length > 0 && (
              <span style={{
                fontSize: 10, fontWeight: 700, padding: '2px 8px', borderRadius: 999,
                background: 'rgba(255,255,255,0.06)', color: 'var(--text-2)',
                border: '1px solid var(--border)',
              }}>
                Turn {aiUserTurns}/10
              </span>
            )}
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            {savedAiSessions.length > 0 && (
              <div style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
                <select
                  aria-label="Resume saved Chart Co-Pilot chat"
                  value={activeAiSessionId}
                  disabled={loadingAiSession}
                  onChange={(e) => handleSelectAiSession(e.target.value)}
                  style={{
                    maxWidth: 220, padding: '4px 9px', borderRadius: 8, fontSize: 11,
                    background: 'var(--bg-2)', border: '1px solid rgba(129,140,248,0.42)',
                    color: 'var(--text-1)', outline: 'none',
                  }}
                >
                  <option value="">+ New Chat ({savedAiSessions.length} synced)</option>
                  {savedAiSessions.map((s) => (
                    <option key={s.id} value={s.id}>
                      ☁ {s.title.length > 30 ? `${s.title.slice(0, 30)}…` : s.title} ({s.turn_count}t)
                    </option>
                  ))}
                </select>
                {activeAiSessionId && (
                  <button
                    type="button"
                    title="Delete this saved chat"
                    onClick={handleDeleteActiveAiSession}
                    style={{
                      padding: '4px 7px', borderRadius: 8, fontSize: 11, fontWeight: 700,
                      background: 'rgba(239,68,68,0.12)', border: '1px solid rgba(239,68,68,0.35)',
                      color: '#fca5a5', cursor: 'pointer',
                    }}
                  >
                    🗑
                  </button>
                )}
              </div>
            )}
            {!llmAvailable && byokAllowed && (
              <button
                type="button"
                onClick={() => setByokOpen((v) => !v)}
                style={{
                  padding: '4px 10px', borderRadius: 8, fontSize: 11, fontWeight: 700,
                  background: byokReady ? 'rgba(56,189,248,0.15)' : 'rgba(99,102,241,0.18)',
                  border: `1px solid ${byokReady ? 'rgba(56,189,248,0.45)' : 'rgba(129,140,248,0.45)'}`,
                  color: byokReady ? '#7dd3fc' : '#c7d2fe',
                  cursor: 'pointer',
                }}
              >
                🔑 {byokReady ? 'Manage Session API Key' : 'Use Own API Key (Early Access)'}
              </button>
            )}
            {aiMessages.length > 0 && (
              <button
                type="button"
                onClick={handleResetAiChat}
                style={{
                  padding: '4px 10px', borderRadius: 8, fontSize: 11, fontWeight: 600,
                  background: 'transparent', border: '1px solid var(--border)',
                  color: 'var(--text-3)', cursor: 'pointer',
                }}
              >
                ↻ Reset Chat
              </button>
            )}
            <span style={{ fontSize: 11, color: aiReady ? 'var(--text-3)' : '#fbbf24', fontWeight: aiReady ? 500 : 600 }}>
              {aiReady
                ? 'Interactive: AI clarifies requirements & shows a live blueprint before pinning · audited'
                : 'AI features are not available right now.'}
            </span>
          </div>
        </div>

        {/* Zero-Persistence Session BYOK Drawer */}
        {!llmAvailable && byokAllowed && byokOpen && (
          <form
            onSubmit={handleVerifyByok}
            style={{
              marginBottom: 12, padding: '12px 14px', borderRadius: 10,
              background: 'rgba(15,23,42,0.75)', border: '1px solid rgba(56,189,248,0.35)',
              display: 'flex', flexDirection: 'column', gap: 9,
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 6 }}>
              <span style={{ fontSize: 12, fontWeight: 700, color: '#bae6fd' }}>
                🔒 Bring Your Own API Key (Zero-Persistence Session Only)
              </span>
              <span style={{ fontSize: 10.5, color: 'var(--text-3)' }}>
                Stored ONLY in this browser tab&apos;s sessionStorage · never saved to database or logs · wiped on tab close/logout.
              </span>
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(170px, 1fr))', gap: 8 }}>
              <select
                aria-label="BYOK Provider"
                value={byokProvider}
                onChange={(e) => { setByokProvider(e.target.value); setByokVerified(false); setByokMsg('') }}
                style={{
                  padding: '7px 10px', borderRadius: 8, fontSize: 12,
                  background: 'var(--bg-2)', border: '1px solid var(--border-2)', color: 'var(--text-1)',
                }}
              >
                {byokProviders.map((p) => (
                  <option key={p.key} value={p.key}>{p.label}</option>
                ))}
              </select>
              <input
                type="password"
                autoComplete="off"
                placeholder="Paste your API key (never persisted)"
                value={byokKey}
                onChange={(e) => { setByokKey(e.target.value); setByokVerified(false); setByokMsg('') }}
                style={{
                  padding: '7px 10px', borderRadius: 8, fontSize: 12,
                  background: 'var(--bg-2)', border: '1px solid var(--border-2)', color: 'var(--text-1)',
                }}
              />
              <input
                type="text"
                placeholder={`Optional model (default: ${byokProviders.find((p) => p.key === byokProvider)?.default_model || 'auto'})`}
                value={byokModel}
                onChange={(e) => setByokModel(e.target.value)}
                style={{
                  padding: '7px 10px', borderRadius: 8, fontSize: 12,
                  background: 'var(--bg-2)', border: '1px solid var(--border-2)', color: 'var(--text-1)',
                }}
              />
            </div>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
              <div style={{ display: 'flex', gap: 8 }}>
                <button
                  type="submit"
                  disabled={byokChecking}
                  style={{
                    padding: '6px 12px', borderRadius: 8, border: 'none', fontSize: 11.5, fontWeight: 700,
                    background: 'linear-gradient(135deg, #0284c7, #6366f1)', color: '#fff', cursor: 'pointer',
                  }}
                >
                  {byokChecking ? 'Verifying…' : 'Test & Use for Session'}
                </button>
                {byokKey && (
                  <button
                    type="button"
                    onClick={handleClearByok}
                    style={{
                      padding: '6px 10px', borderRadius: 8, fontSize: 11.5, fontWeight: 600,
                      background: 'transparent', border: '1px solid var(--border)', color: '#fca5a5', cursor: 'pointer',
                    }}
                  >
                    Clear Key
                  </button>
                )}
              </div>
              {byokMsg && (
                <span style={{ fontSize: 11.5, color: byokVerified ? '#86efac' : '#fca5a5', fontWeight: 600 }}>
                  {byokMsg}
                </span>
              )}
            </div>
          </form>
        )}

        {/* Chat Input Bar */}
        <form onSubmit={handleAiPromptSubmit} style={{ display: 'flex', gap: 8, flexWrap: 'wrap', opacity: aiReady ? 1 : 0.55 }}>
          <input
            type="text"
            disabled={!aiReady || aiLoading || maxAiTurnsReached}
            value={aiPrompt}
            onChange={(e) => { setAiPrompt(e.target.value); setAiError('') }}
            placeholder={
              !aiReady
                ? 'AI features are not available right now — use + New Custom Graph or connect a Session API Key.'
                : aiMessages.length > 0
                  ? 'Reply to refine (e.g., "Switch to horizontal bar", "Filter to AY 2026-2027", "Top 5 schools")…'
                  : 'Describe a chart or ask to brainstorm (e.g., "Build a chart of faculty performance")'
            }
            maxLength={600}
            style={{
              flex: 1, minWidth: 260, padding: '9px 13px', borderRadius: 9, fontSize: 12.5,
              color: 'var(--text-1)', background: 'var(--bg-2)',
              border: '1px solid var(--border-2)', outline: 'none',
              cursor: aiReady ? 'text' : 'not-allowed',
            }}
          />
          <button
            type="submit"
            disabled={aiLoading || !aiReady || maxAiTurnsReached}
            style={{
              padding: '9px 16px', borderRadius: 9, border: 'none', fontSize: 12.5, fontWeight: 700,
              background: aiReady ? 'linear-gradient(135deg, #8b5cf6, #06b6d4)' : 'rgba(148,163,184,0.22)',
              color: '#fff',
              cursor: (aiLoading || !aiReady || maxAiTurnsReached) ? 'not-allowed' : 'pointer',
              opacity: (aiLoading || !aiReady || maxAiTurnsReached) ? 0.55 : 1,
            }}
          >
            {aiLoading ? 'Thinking…' : (aiMessages.length > 0 ? 'Send Reply' : 'Ask Co-Pilot')}
          </button>
          {aiMessages.length > 0 && aiDraft?.status === 'needs_clarification' && (
            <button
              type="button"
              disabled={aiLoading || !aiReady || maxAiTurnsReached}
              onClick={() => sendAiChartTurn({ forceGenerate: true })}
              style={{
                padding: '9px 14px', borderRadius: 9, fontSize: 12, fontWeight: 700,
                background: 'rgba(16,185,129,0.18)', border: '1px solid rgba(16,185,129,0.45)',
                color: '#6ee7b7', cursor: 'pointer',
              }}
            >
              ⚡ Generate Chart Now
            </button>
          )}
        </form>

        {/* Starter Prompts (shown when chat is empty) */}
        {aiMessages.length === 0 && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginTop: 9, opacity: aiReady ? 1 : 0.5 }}>
            <span style={{ fontSize: 10.5, color: 'var(--text-3)', fontWeight: 600 }}>Try:</span>
            {AI_EXAMPLES.map((ex) => (
              <button
                key={ex}
                type="button"
                disabled={!aiReady}
                onClick={() => { if (aiReady) setAiPrompt(ex) }}
                style={{
                  padding: '3px 9px', borderRadius: 999, fontSize: 10.5, fontWeight: 600,
                  background: 'rgba(255,255,255,0.05)', border: '1px solid var(--border)',
                  color: 'var(--text-2)', cursor: aiReady ? 'pointer' : 'not-allowed',
                }}
              >
                {ex}
              </button>
            ))}
          </div>
        )}

        {aiError && (
          <div style={{
            marginTop: 10, padding: '9px 12px', borderRadius: 8, fontSize: 12, color: '#fca5a5',
            background: 'var(--red-dim)', border: '1px solid rgba(239,68,68,0.35)',
          }}>
            {aiError}
          </div>
        )}

        {/* Split-Pane Co-Pilot Workspace: Conversation (Left) + Blueprint & Live Preview (Right) */}
        {aiChatExpanded && (aiMessages.length > 0 || aiDraft) && (
          <div style={{
            marginTop: 14,
            display: 'grid',
            gridTemplateColumns: 'minmax(280px, 1fr) minmax(340px, 1.35fr)',
            gap: 14,
            alignItems: 'start',
          }}>
            {/* Left: Multi-turn Conversation Thread */}
            <div style={{
              padding: 12, borderRadius: 12,
              background: 'rgba(15,23,42,0.55)', border: '1px solid var(--border)',
              maxHeight: 430, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 10,
            }}>
              <div style={{ fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase', letterSpacing: 0.7, color: 'var(--text-3)' }}>
                Conversation Thread
              </div>
              {aiMessages.map((msg, idx) => (
                <div
                  key={idx}
                  style={{
                    alignSelf: msg.role === 'user' ? 'flex-end' : 'flex-start',
                    maxWidth: '92%',
                    padding: '9px 12px',
                    borderRadius: 10,
                    fontSize: 12,
                    lineHeight: 1.45,
                    background: msg.role === 'user'
                      ? 'linear-gradient(135deg, rgba(99,102,241,0.35), rgba(6,182,212,0.28))'
                      : msg.status === 'out_of_domain'
                        ? 'rgba(245,158,11,0.12)'
                        : 'rgba(255,255,255,0.05)',
                    border: msg.role === 'user'
                      ? '1px solid rgba(129,140,248,0.45)'
                      : msg.status === 'out_of_domain'
                        ? '1px solid rgba(245,158,11,0.4)'
                        : '1px solid var(--border)',
                    color: 'var(--text-1)',
                  }}
                >
                  <div style={{ fontSize: 10, fontWeight: 700, marginBottom: 3, color: msg.role === 'user' ? '#c7d2fe' : '#67e8f9' }}>
                    {msg.role === 'user' ? 'You' : msg.status === 'out_of_domain' ? 'PBAS Guardrail' : 'Chart Co-Pilot'}
                  </div>
                  <div>{msg.content}</div>
                  {msg.role === 'assistant' && Array.isArray(msg.questions) && msg.questions.length > 0 && (
                    <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 5 }}>
                      <span style={{ fontSize: 10, fontWeight: 700, color: '#fcd34d' }}>
                        Clarifying questions (click to pre-fill):
                      </span>
                      {msg.questions.map((q, qIdx) => (
                        <button
                          key={qIdx}
                          type="button"
                          onClick={() => setAiPrompt((prev) => (prev ? `${prev} ` : '') + `${q} -> `)}
                          style={{
                            textAlign: 'left', padding: '5px 8px', borderRadius: 7, fontSize: 11,
                            background: 'rgba(250,204,21,0.09)', border: '1px solid rgba(250,204,21,0.28)',
                            color: '#fef08a', cursor: 'pointer',
                          }}
                        >
                          • {q}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              ))}
              {aiLoading && (
                <div style={{ fontSize: 11.5, color: 'var(--text-3)', fontStyle: 'italic' }}>
                  Drafting chart blueprint & running scoped query…
                </div>
              )}
              <div ref={aiChatEndRef} />
            </div>

            {/* Right: Blueprint Overview Card + Live Chart Preview */}
            <div style={{
              padding: 14, borderRadius: 12,
              background: 'var(--surface)', border: '1px solid rgba(34,211,238,0.38)',
              display: 'flex', flexDirection: 'column', gap: 12,
            }}>
              {/* Blueprint Overview Card */}
              {aiDraft?.overview && (
                <div style={{
                  padding: '10px 12px', borderRadius: 10,
                  background: 'rgba(6,182,212,0.08)', border: '1px solid rgba(34,211,238,0.28)',
                  display: 'flex', flexDirection: 'column', gap: 6,
                }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 6 }}>
                    <span style={{ fontSize: 10.5, fontWeight: 800, textTransform: 'uppercase', letterSpacing: 0.7, color: '#22d3ee' }}>
                      Chart Blueprint Overview
                    </span>
                    <span style={{
                      fontSize: 10, fontWeight: 700, padding: '2px 7px', borderRadius: 999,
                      background: aiDraft.status === 'ready' ? 'rgba(34,197,94,0.18)' : 'rgba(245,158,11,0.16)',
                      color: aiDraft.status === 'ready' ? '#86efac' : '#fcd34d',
                    }}>
                      {aiDraft.status === 'ready' ? 'Ready to Pin' : 'Needs Clarification'}
                    </span>
                  </div>
                  {aiDraft.overview.headline && (
                    <div style={{ fontSize: 12.5, fontWeight: 800, color: 'var(--text-1)' }}>
                      {aiDraft.overview.headline}
                    </div>
                  )}
                  <p style={{ fontSize: 12, color: 'var(--text-2)', margin: 0 }}>{aiDraft.overview.summary}</p>
                  {Array.isArray(aiDraft.overview.highlights) && aiDraft.overview.highlights.length > 0 && (
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, fontSize: 10.5, color: 'var(--text-2)' }}>
                      {aiDraft.overview.highlights.map((h, hIdx) => (
                        <span key={hIdx} style={{ padding: '2px 8px', borderRadius: 6, background: 'rgba(255,255,255,0.06)' }}>
                          {h}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* Live Chart Preview + Action Buttons */}
              {aiDraft?.spec && aiDraft?.preview ? (
                <>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', flexWrap: 'wrap', gap: 10 }}>
                    <div>
                      <div style={{ fontSize: 10, fontWeight: 700, textTransform: 'uppercase', letterSpacing: 0.7, color: '#22d3ee' }}>
                        Live Scoped Preview · {(aiDraft.spec?.dataset || '').replace(/_/g, ' ')} · {aiDraft.spec?.chart_type}
                      </div>
                      <h3 style={{ fontSize: 15, fontWeight: 800, color: 'var(--text-1)', margin: '2px 0 0' }}>
                        {aiDraft.title}
                      </h3>
                      {aiDraft.description && (
                        <p style={{ fontSize: 11.5, color: 'var(--text-3)', marginTop: 2 }}>{aiDraft.description}</p>
                      )}
                    </div>
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      <button
                        type="button"
                        onClick={handlePinAiDraft}
                        style={{
                          padding: '7px 13px', borderRadius: 8, border: 'none', fontSize: 12, fontWeight: 700,
                          background: 'linear-gradient(135deg, #10b981, #06b6d4)', color: '#fff', cursor: 'pointer',
                        }}
                      >
                        ✓ Pin to Dashboard
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          openNewBuilder({
                            title: aiDraft.title,
                            description: aiDraft.description,
                            layout_width: aiDraft.layout_width || 'half',
                            spec: aiDraft.spec,
                          })
                          handleResetAiChat()
                        }}
                        style={{
                          padding: '7px 12px', borderRadius: 8, fontSize: 12, fontWeight: 600,
                          background: 'var(--surface-2)', border: '1px solid var(--border-2)',
                          color: 'var(--text-1)', cursor: 'pointer',
                        }}
                      >
                        Customize in Studio
                      </button>
                    </div>
                  </div>
                  <CustomWidgetRenderer data={aiDraft.preview} chartType={aiDraft.spec?.chart_type} />
                </>
              ) : (
                <div style={{
                  padding: '28px 16px', textAlign: 'center', borderRadius: 10,
                  border: '1px dashed var(--border-2)', color: 'var(--text-3)', fontSize: 12,
                }}>
                  {aiDraft?.status === 'out_of_domain'
                    ? 'Ask a PBAS analytics question (e.g., faculty scores by school, research output by category, or dynamic form completion) to generate a live chart preview.'
                    : 'Answer the clarifying questions on the left — or click "Generate Chart Now" — to render your live scoped chart preview here.'}
                </div>
              )}
            </div>
          </div>
        )}
      </section>

      {/* Empty State with 1-Click Starter Templates */}
      {!loading && widgets.length === 0 && (
        <section style={{
          padding: 26, borderRadius: 16, background: 'var(--surface)',
          border: '1px dashed var(--border-2)', marginBottom: 20,
        }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12, marginBottom: 18 }}>
            <div>
              <h2 style={{ fontSize: 17, fontWeight: 800, color: 'var(--text-1)', marginBottom: 4 }}>
                No Custom Graphs Pinned Yet
              </h2>
              <p style={{ fontSize: 12.5, color: 'var(--text-2)' }}>
                Click <strong>+ New Custom Graph</strong> to build from scratch, or pin one of these ready-made institutional charts in 1 click:
              </p>
            </div>
            <button
              type="button"
              onClick={() => openNewBuilder(null)}
              style={{
                padding: '9px 16px', borderRadius: 9, border: 'none', fontSize: 12.5, fontWeight: 700,
                background: 'linear-gradient(135deg, #06b6d4, #6366f1)', color: '#fff', cursor: 'pointer',
              }}
            >
              + Open Chart Studio
            </button>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 12 }}>
            {templates.map((tpl) => (
              <div
                key={tpl.id}
                style={{
                  padding: 15, borderRadius: 12, background: 'var(--bg-2)',
                  border: '1px solid var(--border)', display: 'flex', flexDirection: 'column', gap: 8,
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                  <span style={{ fontSize: 13.5, fontWeight: 700, color: 'var(--text-1)' }}>{tpl.title}</span>
                  <span style={{
                    fontSize: 10, fontWeight: 700, textTransform: 'uppercase', padding: '2px 7px',
                    borderRadius: 999, background: 'rgba(99,102,241,0.16)', color: '#a5b4fc',
                  }}>
                    {tpl.spec.chart_type.replace('_', ' ')}
                  </span>
                </div>
                <p style={{ fontSize: 11.5, color: 'var(--text-3)', lineHeight: 1.45, flex: 1 }}>
                  {tpl.description}
                </p>
                <div style={{ display: 'flex', gap: 8, marginTop: 4 }}>
                  <button
                    type="button"
                    onClick={() => handleQuickPinTemplate(tpl)}
                    style={{
                      flex: 1, padding: '7px 10px', borderRadius: 8, border: 'none', fontSize: 11.5, fontWeight: 700,
                      background: 'rgba(34,211,238,0.16)', color: '#22d3ee', cursor: 'pointer',
                    }}
                  >
                    Pin Now
                  </button>
                  <button
                    type="button"
                    onClick={() => openNewBuilder(tpl)}
                    style={{
                      padding: '7px 10px', borderRadius: 8, fontSize: 11.5, fontWeight: 600,
                      background: 'var(--surface-2)', border: '1px solid var(--border-2)', color: 'var(--text-2)',
                      cursor: 'pointer',
                    }}
                  >
                    Customize
                  </button>
                </div>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* Responsive 2-Column PowerBI-Style Grid */}
      {widgets.length > 0 && (
        <div style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(2, minmax(0, 1fr))',
          gap: 16,
        }}>
          {widgets.map((widget, index) => {
            const isFull = widget.layout_width === 'full'
            const isShared = widget.visibility === 'shared'
            return (
              <article
                key={widget.id}
                data-custom-widget-id={widget.id}
                style={{
                  gridColumn: isFull ? '1 / -1' : 'span 1',
                  background: 'var(--surface)', border: '1px solid var(--border-2)',
                  borderRadius: 15, padding: '18px 20px',
                  display: 'flex', flexDirection: 'column', gap: 14,
                  minWidth: 0,
                }}
              >
                {/* Card Header */}
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 10 }}>
                  <div style={{ minWidth: 0 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginBottom: 4 }}>
                      <span style={{
                        fontSize: 10, fontWeight: 700, textTransform: 'uppercase', letterSpacing: 0.5,
                        padding: '2px 7px', borderRadius: 999,
                        background: isShared ? 'rgba(34,211,238,0.14)' : 'rgba(168,85,247,0.16)',
                        color: isShared ? '#22d3ee' : '#d8b4fe',
                      }}>
                        {isShared ? 'Shared' : 'Private'}
                      </span>
                      <span style={{ fontSize: 10.5, color: 'var(--text-3)' }}>
                        {widget.data?.academic_year || widget.spec?.filters?.academic_year || 'Latest'} · {(widget.spec?.dataset || '').replace(/_/g, ' ')}
                      </span>
                    </div>
                    <h3 style={{ fontSize: 15.5, fontWeight: 800, color: 'var(--text-1)', margin: 0 }}>
                      {widget.title}
                    </h3>
                    {widget.description && (
                      <p style={{ fontSize: 11.5, color: 'var(--text-3)', marginTop: 3 }}>
                        {widget.description}
                      </p>
                    )}
                  </div>

                  {/* Card Actions */}
                  <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
                    <button
                      type="button"
                      title="Export chart data as CSV"
                      onClick={() => customAnalyticsApi.exportCsv(widget.title, widget.spec, globalYear)}
                      style={{
                        padding: '5px 8px', borderRadius: 6, fontSize: 11, fontWeight: 600,
                        background: 'var(--surface-2)', border: '1px solid var(--border)', color: 'var(--text-2)',
                        cursor: 'pointer',
                      }}
                    >
                      CSV
                    </button>
                    {widget.can_edit && (
                      <>
                        <button
                          type="button"
                          title={isFull ? 'Switch to Half Width' : 'Expand to Full Width'}
                          onClick={() => handleToggleWidth(widget)}
                          style={{
                            padding: '5px 8px', borderRadius: 6, fontSize: 11, fontWeight: 600,
                            background: 'var(--surface-2)', border: '1px solid var(--border)', color: 'var(--text-2)',
                            cursor: 'pointer',
                          }}
                        >
                          {isFull ? '◧ Half' : '▭ Wide'}
                        </button>
                        <button
                          type="button"
                          title="Move Earlier"
                          disabled={index === 0}
                          onClick={() => handleMove(index, -1)}
                          style={{
                            padding: '5px 7px', borderRadius: 6, fontSize: 11,
                            background: 'var(--surface-2)', border: '1px solid var(--border)', color: 'var(--text-2)',
                            cursor: index === 0 ? 'not-allowed' : 'pointer', opacity: index === 0 ? 0.35 : 1,
                          }}
                        >
                          ↑
                        </button>
                        <button
                          type="button"
                          title="Move Later"
                          disabled={index === widgets.length - 1}
                          onClick={() => handleMove(index, 1)}
                          style={{
                            padding: '5px 7px', borderRadius: 6, fontSize: 11,
                            background: 'var(--surface-2)', border: '1px solid var(--border)', color: 'var(--text-2)',
                            cursor: index === widgets.length - 1 ? 'not-allowed' : 'pointer',
                            opacity: index === widgets.length - 1 ? 0.35 : 1,
                          }}
                        >
                          ↓
                        </button>
                        <button
                          type="button"
                          title="Edit Custom Graph"
                          onClick={() => openEditBuilder(widget)}
                          style={{
                            padding: '5px 8px', borderRadius: 6, fontSize: 11, fontWeight: 600,
                            background: 'rgba(99,102,241,0.16)', border: '1px solid rgba(99,102,241,0.35)',
                            color: '#c7d2fe', cursor: 'pointer',
                          }}
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          title="Delete Custom Graph"
                          onClick={() => handleDelete(widget)}
                          style={{
                            padding: '5px 8px', borderRadius: 6, fontSize: 11, fontWeight: 600,
                            background: 'var(--red-dim)', border: '1px solid rgba(239,68,68,0.3)',
                            color: '#fca5a5', cursor: 'pointer',
                          }}
                        >
                          ✕
                        </button>
                      </>
                    )}
                  </div>
                </div>

                {/* Chart Body */}
                <div style={{ flex: 1 }}>
                  {widget.data_error ? (
                    <div style={{
                      padding: '12px 14px', borderRadius: 9, fontSize: 12, color: '#fca5a5',
                      background: 'var(--red-dim)', border: '1px solid rgba(239,68,68,0.3)',
                    }}>
                      {widget.data_error}
                    </div>
                  ) : (
                    <CustomWidgetRenderer data={widget.data} chartType={widget.spec?.chart_type} />
                  )}
                </div>

                {/* Card Footer */}
                <div style={{
                  display: 'flex', justifyContent: 'space-between', alignItems: 'center',
                  borderTop: '1px solid var(--border)', paddingTop: 9, fontSize: 11, color: 'var(--text-3)',
                }}>
                  <span>
                    {widget.data?.metric_label || widget.spec?.metric} · {widget.data?.summary?.total_records ?? 0} records
                  </span>
                  <span>By {widget.created_by || 'Admin'}</span>
                </div>
              </article>
            )
          })}
        </div>
      )}

      <ChartBuilderModal
        open={builderOpen}
        metadata={metadata}
        editingWidget={editingWidget}
        initialTemplate={initialTemplate}
        onClose={() => setBuilderOpen(false)}
        onSaved={handleSaved}
      />
    </main>
  )
}
