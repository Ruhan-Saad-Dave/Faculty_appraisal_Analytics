const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || ''
const ANALYTICS_BYOK_SESSION_KEY = 'pbas_analytics_llm_byok_session'
const DEFAULT_AI_ERROR =
  'Something went wrong while processing your AI request. Please try again or contact the administrator.'

export function getSavedAnalyticsByokSession() {
  try {
    const raw = sessionStorage.getItem(ANALYTICS_BYOK_SESSION_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object' || !parsed.apiKey) return null
    return parsed
  } catch {
    return null
  }
}

export function saveAnalyticsByokSession(session) {
  try {
    if (!session || !session.apiKey) {
      sessionStorage.removeItem(ANALYTICS_BYOK_SESSION_KEY)
      return
    }
    sessionStorage.setItem(
      ANALYTICS_BYOK_SESSION_KEY,
      JSON.stringify({
        provider: session.provider || 'gemini',
        apiKey: session.apiKey,
        model: session.model || '',
        verified: Boolean(session.verified),
      }),
    )
  } catch {}
}

function authHeaders(extra = {}) {
  const token = localStorage.getItem('access_token') || localStorage.getItem('token') || ''
  return {
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...extra,
  }
}

async function handleJson(res, fallbackMsg) {
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    const detail = Array.isArray(data.detail)
      ? data.detail.map((d) => d.msg || JSON.stringify(d)).join('; ')
      : data.detail
    throw new Error(detail || `${fallbackMsg} (HTTP ${res.status})`)
  }
  return data
}

export const customAnalyticsApi = {
  async getMetadata() {
    const res = await fetch(`${API_BASE_URL}/api/v1/analytics/custom/metadata`, {
      headers: authHeaders(),
    })
    return handleJson(res, 'Failed to load Custom Analytics metadata')
  },

  async preview(spec, academicYear = '') {
    const qs = academicYear ? `?academic_year=${encodeURIComponent(academicYear)}` : ''
    const res = await fetch(`${API_BASE_URL}/api/v1/analytics/custom/preview${qs}`, {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(spec),
    })
    return handleJson(res, 'Failed to preview custom chart')
  },

  async listWidgets(academicYear = '') {
    const params = new URLSearchParams({ include_data: 'true' })
    if (academicYear) params.set('academic_year', academicYear)
    const res = await fetch(`${API_BASE_URL}/api/v1/analytics/custom/widgets?${params.toString()}`, {
      headers: authHeaders(),
    })
    return handleJson(res, 'Failed to load custom dashboard widgets')
  },

  async createWidget(payload) {
    const res = await fetch(`${API_BASE_URL}/api/v1/analytics/custom/widgets`, {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(payload),
    })
    return handleJson(res, 'Failed to save custom chart')
  },

  async updateWidget(id, payload) {
    const res = await fetch(`${API_BASE_URL}/api/v1/analytics/custom/widgets/${encodeURIComponent(id)}`, {
      method: 'PUT',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(payload),
    })
    return handleJson(res, 'Failed to update custom chart')
  },

  async deleteWidget(id) {
    const res = await fetch(`${API_BASE_URL}/api/v1/analytics/custom/widgets/${encodeURIComponent(id)}`, {
      method: 'DELETE',
      headers: authHeaders(),
    })
    return handleJson(res, 'Failed to delete custom chart')
  },

  async reorderWidgets(orderedIds) {
    const res = await fetch(`${API_BASE_URL}/api/v1/analytics/custom/widgets/reorder`, {
      method: 'PUT',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ ordered_ids: orderedIds }),
    })
    return handleJson(res, 'Failed to reorder widgets')
  },

  async exportCsv(title, spec, academicYear = '') {
    const qs = academicYear ? `?academic_year=${encodeURIComponent(academicYear)}` : ''
    const res = await fetch(`${API_BASE_URL}/api/v1/analytics/custom/export-csv${qs}`, {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ title, spec }),
    })
    if (!res.ok) {
      const data = await res.json().catch(() => ({}))
      throw new Error(data.detail || `CSV export failed (HTTP ${res.status})`)
    }
    const blob = await res.blob()
    const slug = (title || 'custom_chart').replace(/[^A-Za-z0-9_-]+/g, '_').slice(0, 50)
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `PBAS_${slug}.csv`
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  },

  async getLlmStatus(probe = true, force = false) {
    const qs = `?probe=${probe ? 'true' : 'false'}${force ? '&force=true' : ''}`
    const res = await fetch(`${API_BASE_URL}/api/v1/analytics/custom/llm-status${qs}`, {
      headers: authHeaders(),
    })
    return handleJson(res, 'Failed to check Local LLM status')
  },

  async verifyByok({ provider = 'gemini', apiKey = '', model = '' } = {}) {
    const res = await fetch(`${API_BASE_URL}/api/v1/analytics/custom/verify-byok`, {
      method: 'POST',
      headers: authHeaders({
        'X-LLM-BYOK-Provider': provider,
        'X-LLM-BYOK-Key': apiKey,
        ...(model ? { 'X-LLM-BYOK-Model': model } : {}),
      }),
    })
    return handleJson(res, DEFAULT_AI_ERROR)
  },

  async listAiSessions() {
    const res = await fetch(`${API_BASE_URL}/api/v1/analytics/custom/ai-sessions`, {
      headers: authHeaders(),
    })
    return handleJson(res, 'Failed to load saved AI chats')
  },

  async getAiSession(sessionId) {
    const res = await fetch(`${API_BASE_URL}/api/v1/analytics/custom/ai-sessions/${encodeURIComponent(sessionId)}`, {
      headers: authHeaders(),
    })
    return handleJson(res, 'Failed to resume saved AI chat')
  },

  async deleteAiSession(sessionId) {
    const res = await fetch(`${API_BASE_URL}/api/v1/analytics/custom/ai-sessions/${encodeURIComponent(sessionId)}`, {
      method: 'DELETE',
      headers: authHeaders(),
    })
    return handleJson(res, 'Failed to delete saved AI chat')
  },

  async aiDraftChart(input) {
    // Support both legacy bare string `aiDraftChart(prompt)` and conversational object
    const opts = typeof input === 'string' ? { prompt: input } : (input || {})
    const {
      prompt = '',
      conversationHistory = [],
      currentDraft = null,
      sessionId = null,
      forceGenerate = false,
      byok = null,
    } = opts

    const extraHeaders = { 'Content-Type': 'application/json' }
    if (byok && byok.apiKey) {
      extraHeaders['X-LLM-BYOK-Provider'] = byok.provider || 'gemini'
      extraHeaders['X-LLM-BYOK-Key'] = byok.apiKey
      if (byok.model) extraHeaders['X-LLM-BYOK-Model'] = byok.model
    }

    const res = await fetch(`${API_BASE_URL}/api/v1/analytics/custom/ai-draft-chart`, {
      method: 'POST',
      headers: authHeaders(extraHeaders),
      body: JSON.stringify({
        prompt,
        conversation_history: conversationHistory,
        current_draft: currentDraft,
        session_id: sessionId || undefined,
        force_generate: Boolean(forceGenerate),
      }),
    })
    return handleJson(res, DEFAULT_AI_ERROR)
  },
}
