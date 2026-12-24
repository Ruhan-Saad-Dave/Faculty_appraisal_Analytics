import { useEffect, useState } from 'react'

const ANALYTICS_FAQS = [
  {
    q: 'What does "Effective Grand Max" mean?',
    a: 'Different schools use Standard, Creative, or Dynamic Forms with different total marks. Effective Grand Max computes each faculty member’s true maximum marks dynamically so percentage bands remain fair across all schools.',
  },
  {
    q: 'How are co-authored papers and joint grants counted?',
    a: 'PBAS Analytics uses 3-layer entity resolution (DOI/ISBN/File No, normalized titles, and fuzzy clustering) so institutional totals count each co-authored paper or joint funded project once, while every co-author and Co-PI retains 100% personal credit.',
  },
  {
    q: 'Why do I only see my own school or department?',
    a: 'Analytics enforces live role-based confidentiality scoping (All University, Division, School, or Department) configured by Super Admin. Cross-school records are blocked server-side.',
  },
  {
    q: 'How do I create custom charts?',
    a: 'Open Custom Analytics Studio from the sidebar to build Bar, Horizontal Bar, Donut, Line, KPI, or Table widgets with live filters, or use the AI Chart Co-Pilot when the Local LLM is online.',
  },
]

export default function AnalyticsSupportChat({ user }) {
  const [open, setOpen] = useState(false)
  const [llmOnline, setLlmOnline] = useState(false)

  useEffect(() => {
    let active = true
    const token = localStorage.getItem('access_token')
    const base = (import.meta.env.VITE_API_BASE_URL || '/api/v1').replace(/\/$/, '')
    fetch(`${base}/analytics/custom/llm-status`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (active && d) setLlmOnline(Boolean(d.available))
      })
      .catch(() => {})
    return () => { active = false }
  }, [])

  const scopeLabel = user?.scope_label || user?.scope || 'Authorized Scope'

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        title="Analytics Quick Help & Guide"
        style={{
          position: 'fixed',
          bottom: 22,
          right: 22,
          zIndex: 1050,
          padding: '10px 15px',
          borderRadius: 999,
          border: '1px solid rgba(148,163,184,0.35)',
          background: 'linear-gradient(135deg, #1e293b, #0f172a)',
          color: '#f8fafc',
          fontSize: 12.5,
          fontWeight: 600,
          cursor: 'pointer',
          boxShadow: '0 10px 26px rgba(0,0,0,0.32)',
        }}
      >
        {open ? '✕ Close Help' : '✨ Analytics Help'}
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="Analytics Support Assistant"
          style={{
            position: 'fixed',
            bottom: 72,
            right: 22,
            width: 'min(370px, calc(100vw - 28px))',
            maxHeight: 'min(520px, calc(100vh - 100px))',
            background: '#0f172a',
            color: '#f8fafc',
            border: '1px solid rgba(148,163,184,0.28)',
            borderRadius: 14,
            boxShadow: '0 22px 60px rgba(0,0,0,0.45)',
            display: 'flex',
            flexDirection: 'column',
            overflow: 'hidden',
            zIndex: 1049,
          }}
        >
          <div style={{ padding: '12px 14px', borderBottom: '1px solid rgba(148,163,184,0.2)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <div>
              <div style={{ fontSize: 13.5, fontWeight: 700 }}>Analytics Help & KPI Guide</div>
              <div style={{ fontSize: 11, color: '#94a3b8', marginTop: 2 }}>
                Scope: <strong style={{ color: '#e2e8f0' }}>{scopeLabel}</strong> • {llmOnline ? 'AI Co-Pilot Online' : 'AI features are not available right now.'}
              </div>
            </div>
            <button type="button" onClick={() => setOpen(false)} style={{ background: 'none', border: 'none', color: '#94a3b8', cursor: 'pointer', fontSize: 15 }}>✕</button>
          </div>

          <div style={{ flex: 1, overflowY: 'auto', padding: 12, display: 'flex', flexDirection: 'column', gap: 10 }}>
            {!llmOnline && (
              <div style={{ padding: '9px 11px', borderRadius: 8, background: 'rgba(245,158,11,0.12)', border: '1px solid rgba(245,158,11,0.3)', color: '#fde68a', fontSize: 11.5, lineHeight: 1.45 }}>
                AI features are not available right now. Use these live KPI & Dashboard guides anytime (and open <strong>Custom Analytics Studio</strong> once the Local LLM VM is online).
              </div>
            )}
            {ANALYTICS_FAQS.map((item, idx) => (
              <div key={idx} style={{ padding: '10px 12px', borderRadius: 10, background: 'rgba(30,41,59,0.75)', border: '1px solid rgba(148,163,184,0.18)' }}>
                <div style={{ fontSize: 12, fontWeight: 700, color: '#e2e8f0' }}>{item.q}</div>
                <div style={{ fontSize: 11.5, color: '#cbd5e1', marginTop: 4, lineHeight: 1.5 }}>{item.a}</div>
              </div>
            ))}
          </div>
          <div style={{ fontSize: 10, color: '#94a3b8', textAlign: 'center', padding: '8px 12px', borderTop: '1px solid rgba(148,163,184,0.18)', lineHeight: 1.35 }}>
            AI responses may not always be accurate. Please verify important metrics or contact HR / the System Administrator if you have doubts.
          </div>
        </div>
      )}
    </>
  )
}
