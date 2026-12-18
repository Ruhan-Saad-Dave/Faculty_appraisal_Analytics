import { useCallback, useEffect, useState } from 'react'
import { customAnalyticsApi } from '../services/customAnalyticsApi'
import CustomWidgetRenderer from '../components/custom-analytics/CustomWidgetRenderer'
import ChartBuilderModal from '../components/custom-analytics/ChartBuilderModal'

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

  // AI Chart Prompt Bar state (pluggable Local LLM VM)
  const [llmStatus, setLlmStatus] = useState(null)
  const [aiPrompt, setAiPrompt] = useState('')
  const [aiLoading, setAiLoading] = useState(false)
  const [aiError, setAiError] = useState('')
  const [aiDraft, setAiDraft] = useState(null)

  const AI_EXAMPLES = [
    'Average final percentage by school as a horizontal bar for 2026-2027',
    'Plot multi-year average score trend as a line chart',
    'Show research outputs by category as a donut chart',
    'Compare Built-in vs Dynamic form completion rate',
  ]

  const loadAll = useCallback(async (yr = globalYear) => {
    setLoading(true)
    setError('')
    try {
      const [metaRes, widRes, llmRes] = await Promise.all([
        customAnalyticsApi.getMetadata(),
        customAnalyticsApi.listWidgets(yr),
        customAnalyticsApi.getLlmStatus().catch(() => null),
      ])
      setMetadata(metaRes)
      setWidgets(widRes.widgets || [])
      setAccessScope(widRes.access_scope || metaRes.access_scope || null)
      if (llmRes) setLlmStatus(llmRes)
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

  async function handleAiPromptSubmit(e) {
    e.preventDefault()
    setAiError('')
    if (!llmAvailable) {
      setAiError('AI features are not available right now.')
      return
    }
    if (!aiPrompt.trim() || aiPrompt.trim().length < 3) {
      setAiError('Describe the chart you want to create (e.g., "Average final % by school").')
      return
    }
    setAiLoading(true)
    try {
      const res = await customAnalyticsApi.aiDraftChart(aiPrompt.trim())
      setAiDraft(res)
    } catch (err) {
      setAiDraft(null)
      setAiError(err.message || 'Unable to generate chart from prompt.')
    } finally {
      setAiLoading(false)
    }
  }

  async function handlePinAiDraft() {
    if (!aiDraft) return
    setError('')
    try {
      const canShared = Boolean(metadata?.permissions?.can_publish_shared)
      const created = await customAnalyticsApi.createWidget({
        title: aiDraft.title,
        description: aiDraft.description || '',
        spec: aiDraft.spec,
        visibility: canShared ? 'shared' : 'private',
        layout_width: aiDraft.layout_width || 'half',
        is_pinned: true,
      })
      setWidgets((prev) => [...prev, created])
      setAiDraft(null)
      setAiPrompt('')
      flashNotice(`Pinned AI chart "${created.title}" to Custom Dashboard`)
    } catch (err) {
      setAiError(err.message || 'Failed to pin AI chart.')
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

      {/* Ask AI to Build a Chart (Pluggable Local LLM VM) */}
      <section style={{
        marginBottom: 20, padding: '16px 18px', borderRadius: 14,
        background: llmAvailable
          ? 'linear-gradient(135deg, rgba(99,102,241,0.11), rgba(6,182,212,0.08))'
          : 'rgba(15,23,42,0.55)',
        border: llmAvailable
          ? '1px solid rgba(129,140,248,0.32)'
          : '1px solid rgba(148,163,184,0.2)',
      }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 10 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <span style={{ fontSize: 12.5, fontWeight: 800, color: llmAvailable ? '#e0e7ff' : 'var(--text-2)' }}>
              ✨ Ask AI to Build a Chart
            </span>
            <span style={{
              fontSize: 10, fontWeight: 700, padding: '2px 8px', borderRadius: 999,
              background: llmAvailable ? 'rgba(34,197,94,0.18)' : 'rgba(245,158,11,0.15)',
              color: llmAvailable ? '#86efac' : '#fcd34d',
              border: `1px solid ${llmAvailable ? 'rgba(34,197,94,0.4)' : 'rgba(245,158,11,0.35)'}`,
            }}>
              {llmAvailable ? (llmStatus?.mode_label || 'Online') : 'Unavailable (Offline)'}
            </span>
          </div>
          <span style={{ fontSize: 11, color: llmAvailable ? 'var(--text-3)' : '#fbbf24', fontWeight: llmAvailable ? 500 : 600 }}>
            {llmAvailable
              ? 'Privacy-safe: zero faculty PII leaves PBAS · strictly scope-enforced'
              : 'AI features are not available right now.'}
          </span>
        </div>

        <form onSubmit={handleAiPromptSubmit} style={{ display: 'flex', gap: 8, flexWrap: 'wrap', opacity: llmAvailable ? 1 : 0.55 }}>
          <input
            type="text"
            disabled={!llmAvailable}
            value={aiPrompt}
            onChange={(e) => { setAiPrompt(e.target.value); setAiError('') }}
            placeholder={
              llmAvailable
                ? 'e.g., "Show average final percentage by school as a horizontal bar for 2026-2027"'
                : 'AI features are not available right now — use + New Custom Graph or Starter Templates below.'
            }
            maxLength={600}
            style={{
              flex: 1, minWidth: 260, padding: '9px 13px', borderRadius: 9, fontSize: 12.5,
              color: 'var(--text-1)', background: 'var(--bg-2)',
              border: '1px solid var(--border-2)', outline: 'none',
              cursor: llmAvailable ? 'text' : 'not-allowed',
            }}
          />
          <button
            type="submit"
            disabled={aiLoading || !llmAvailable}
            style={{
              padding: '9px 16px', borderRadius: 9, border: 'none', fontSize: 12.5, fontWeight: 700,
              background: llmAvailable ? 'linear-gradient(135deg, #8b5cf6, #06b6d4)' : 'rgba(148,163,184,0.22)',
              color: '#fff',
              cursor: (aiLoading || !llmAvailable) ? 'not-allowed' : 'pointer',
              opacity: (aiLoading || !llmAvailable) ? 0.55 : 1,
            }}
          >
            {aiLoading ? 'Generating…' : 'Generate Graph'}
          </button>
        </form>

        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginTop: 9, opacity: llmAvailable ? 1 : 0.5 }}>
          <span style={{ fontSize: 10.5, color: 'var(--text-3)', fontWeight: 600 }}>Try:</span>
          {AI_EXAMPLES.map((ex) => (
            <button
              key={ex}
              type="button"
              disabled={!llmAvailable}
              onClick={() => { if (llmAvailable) setAiPrompt(ex) }}
              style={{
                padding: '3px 9px', borderRadius: 999, fontSize: 10.5, fontWeight: 600,
                background: 'rgba(255,255,255,0.05)', border: '1px solid var(--border)',
                color: 'var(--text-2)', cursor: llmAvailable ? 'pointer' : 'not-allowed',
              }}
            >
              {ex}
            </button>
          ))}
        </div>

        {aiError && (
          <div style={{
            marginTop: 10, padding: '9px 12px', borderRadius: 8, fontSize: 12, color: '#fca5a5',
            background: 'var(--red-dim)', border: '1px solid rgba(239,68,68,0.35)',
          }}>
            {aiError}
          </div>
        )}

        {aiDraft && (
          <div style={{
            marginTop: 14, padding: 16, borderRadius: 12,
            background: 'var(--surface)', border: '1px solid rgba(34,211,238,0.4)',
            display: 'flex', flexDirection: 'column', gap: 12,
          }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', flexWrap: 'wrap', gap: 10 }}>
              <div>
                <div style={{ fontSize: 10, fontWeight: 700, textTransform: 'uppercase', letterSpacing: 0.7, color: '#22d3ee' }}>
                  AI-Generated Preview · {(aiDraft.spec?.dataset || '').replace(/_/g, ' ')} · {aiDraft.spec?.chart_type}
                </div>
                <h3 style={{ fontSize: 15.5, fontWeight: 800, color: 'var(--text-1)', margin: '2px 0 0' }}>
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
                    setAiDraft(null)
                  }}
                  style={{
                    padding: '7px 12px', borderRadius: 8, fontSize: 12, fontWeight: 600,
                    background: 'var(--surface-2)', border: '1px solid var(--border-2)',
                    color: 'var(--text-1)', cursor: 'pointer',
                  }}
                >
                  Customize in Studio
                </button>
                <button
                  type="button"
                  onClick={() => setAiDraft(null)}
                  style={{
                    padding: '7px 10px', borderRadius: 8, fontSize: 12, fontWeight: 600,
                    background: 'transparent', border: '1px solid var(--border)',
                    color: 'var(--text-3)', cursor: 'pointer',
                  }}
                >
                  ✕
                </button>
              </div>
            </div>

            <CustomWidgetRenderer data={aiDraft.preview} chartType={aiDraft.spec?.chart_type} />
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
