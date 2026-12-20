const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || ''

function getStoredToken() {
  return localStorage.getItem('access_token') || localStorage.getItem('token') || ''
}

function authHeaders() {
  const token = getStoredToken()
  return token ? { Authorization: `Bearer ${token}` } : {}
}

function buildQuery(params = {}) {
  const sp = new URLSearchParams()
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '' && v !== 'all') {
      sp.set(k, String(v))
    }
  })
  const qs = sp.toString()
  return qs ? `?${qs}` : ''
}

export const hrAnalyticsApi = {
  async login(email, password) {
    const res = await fetch(`${API_BASE_URL}/api/v1/auth/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email, password }),
    })
    const data = await res.json().catch(() => ({}))
    if (!res.ok) {
      throw new Error(data.detail || data.user_message || `Login failed (HTTP ${res.status})`)
    }
    const token = data.token || data.access_token
    if (token) {
      localStorage.setItem('access_token', token)
      localStorage.setItem('analytics_profile', JSON.stringify(data.profile || {}))
    }
    return data
  },

  async me() {
    const res = await fetch(`${API_BASE_URL}/api/v1/auth/me`, {
      headers: authHeaders(),
    })
    if (!res.ok) {
      const data = await res.json().catch(() => ({}))
      const err = new Error(data.detail || `HTTP ${res.status}`)
      err.status = res.status
      throw err
    }
    return res.json()
  },

  logout() {
    localStorage.removeItem('access_token')
    localStorage.removeItem('token')
    localStorage.removeItem('analytics_profile')
    try {
      sessionStorage.removeItem('pbas_analytics_llm_byok_session')
    } catch {}
  },

  async getExecutiveReport(filters = {}) {
    const res = await fetch(
      `${API_BASE_URL}/api/v1/analytics/hr/executive-report${buildQuery(filters)}`,
      { headers: authHeaders() },
    )
    const data = await res.json().catch(() => ({}))
    if (!res.ok) {
      throw new Error(data.detail || `Failed to load HR Executive Report (HTTP ${res.status})`)
    }
    return data
  },

  async exportReport(format = 'xlsx', filters = {}) {
    const res = await fetch(
      `${API_BASE_URL}/api/v1/analytics/hr/export${buildQuery({ ...filters, format })}`,
      { headers: authHeaders() },
    )
    if (!res.ok) {
      const data = await res.json().catch(() => ({}))
      throw new Error(data.detail || `Export failed (HTTP ${res.status})`)
    }
    const blob = await res.blob()
    const yr = (filters.academic_year || 'all').replace('/', '-')
    const ext = format === 'csv' ? 'csv' : 'xlsx'
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `PBAS_HR_Executive_Report_${yr}.${ext}`
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  },

  async getEmployeeDossier(email, academicYear = '') {
    const res = await fetch(
      `${API_BASE_URL}/api/v1/analytics/hr/dossier${buildQuery({ email, academic_year: academicYear })}`,
      { headers: authHeaders() },
    )
    const data = await res.json().catch(() => ({}))
    if (!res.ok) {
      throw new Error(data.detail || `Failed to load employee dossier (HTTP ${res.status})`)
    }
    return data
  },

  async getDynamicFormsReport(filters = {}) {
    const res = await fetch(
      `${API_BASE_URL}/api/v1/analytics/hr/dynamic-forms${buildQuery(filters)}`,
      { headers: authHeaders() },
    )
    const data = await res.json().catch(() => ({}))
    if (!res.ok) {
      throw new Error(data.detail || `Failed to load Dynamic Form Analytics (HTTP ${res.status})`)
    }
    return data
  },

  async exportDynamicFormsReport(format = 'xlsx', filters = {}) {
    const res = await fetch(
      `${API_BASE_URL}/api/v1/analytics/hr/dynamic-forms/export${buildQuery({ ...filters, format })}`,
      { headers: authHeaders() },
    )
    if (!res.ok) {
      const data = await res.json().catch(() => ({}))
      throw new Error(data.detail || `Dynamic Form export failed (HTTP ${res.status})`)
    }
    const blob = await res.blob()
    const fam = (filters.form_family || 'dynamic_form').replace('/', '-')
    const yr = (filters.academic_year || 'all').replace('/', '-')
    const ext = format === 'csv' ? 'csv' : 'xlsx'
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `PBAS_DynamicForm_${fam}_${yr}.${ext}`
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  },
}
