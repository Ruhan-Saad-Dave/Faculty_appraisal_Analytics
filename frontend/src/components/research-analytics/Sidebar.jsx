import { useState } from 'react'
import { createPortal } from 'react-dom'

const Icon = ({ d, size = 15 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none"
    stroke="currentColor" strokeWidth="1.75" strokeLinecap="round"
    strokeLinejoin="round" aria-hidden="true" style={{ flexShrink: 0 }}>
    {Array.isArray(d) ? d.map((p, i) => <path key={i} d={p} />) : <path d={d} />}
  </svg>
)

const ICONS = {
  'hr-executive':          <Icon d={['M9 5H7a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2','M9 5a2 2 0 0 1 4 0H9z','M9 12h6','M9 16h4']} />,
  'custom-dashboard':      <Icon d={['M3 3h8v8H3z','M13 3h8v5h-8z','M13 10h8v11h-8z','M3 13h8v8H3z']} />,
  'hr-dynamic-forms':      <Icon d={['M12 2L2 7l10 5 10-5-10-5z','M2 17l10 5 10-5','M2 12l10 5 10-5']} />,
  'hr-non-teaching':       <Icon d={['M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2','M9 7a4 4 0 1 0 0-8 4 4 0 0 0 0 8z','M23 21v-2a4 4 0 0 0-3-3.87']} />,
  'hr-bottlenecks':        <Icon d={['M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z','M12 6v6l4 2']} />,
  overview:                <Icon d={['M3 3h7v7H3z','M14 3h7v7h-7z','M14 14h7v7h-7z','M3 14h7v7H3z']} />,
  publications:            <Icon d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zM14 2v6h6M16 13H8M16 17H8M10 9H8" />,
  books:                   <Icon d={['M4 19.5A2.5 2.5 0 0 1 6.5 17H20','M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z']} />,
  patents:                 <Icon d="M12 2l2.4 7.4H22l-6.2 4.5 2.4 7.4L12 17l-6.2 4.3 2.4-7.4L2 9.4h7.6z" />,
  projects:                <Icon d={['M12 2v20','M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6']} />,
  guidance:                <Icon d={['M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2','M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z','M23 21v-2a4 4 0 0 0-3-3.87','M16 3.13a4 4 0 0 1 0 7.75']} />,
  conferences:             <Icon d={['M8 2v4','M16 2v4','M3 10h18','M3 6a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z']} />,
  pipeline:                <Icon d="M22 12h-4l-3 9L9 3l-3 9H2" />,
  'faculty-performance':   <Icon d={['M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2','M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z']} />,
  'department-performance':<Icon d={['M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z','M9 22V12h6v10']} />,
  'school-performance':    <Icon d={['M2 20h20','M4 20V10','M20 20V10','M12 2l8 8H4z','M9 20v-5h6v5']} />,
  'teaching-balance':      <Icon d={['M12 3v18','M3 9l4-4 4 4','M17 19l4-4-4-4','M7 9h10','M7 15h10']} />,
  completion:              <Icon d={['M9 11l3 3L22 4','M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11']} />,
  'data-quality':          <Icon d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />,
}

export const ANALYTICS_NAV_GROUPS = [
  {
    title: 'HR & Executive Reports',
    accent: '#818cf8',
    items: [
      {
        id: 'hr-executive',
        label: 'HR Executive Report',
        desc: 'University-wide appraisal scoreboard combining Built-in & Dynamic Forms, multi-tier reviewer marks, YoY trends, and Excel/CSV exports.',
      },
      {
        id: 'custom-dashboard',
        label: 'Custom Dashboard',
        desc: 'PowerBI-style Chart Studio to build, customize, AI-prompt, and pin interactive graphs across all appraisal datasets.',
      },
      {
        id: 'hr-dynamic-forms',
        label: 'Dynamic Form Analytics',
        desc: 'Section-by-section scores, completion rates, proof counts, and faculty score matrices for custom Form Builder appraisals.',
      },
      {
        id: 'hr-non-teaching',
        label: 'Non-Teaching Staff',
        desc: 'Dedicated scoreboard tracking Reporting Officer, Registrar, and VC scores for non-teaching administrative staff.',
      },
      {
        id: 'hr-bottlenecks',
        label: 'Bottlenecks & Pending',
        desc: 'Pinpoints overdue reviewer queues, days-pending SLA delays, and faculty who have not yet submitted their appraisal.',
      },
    ],
  },
  {
    title: 'Research Analytics',
    accent: '#22d3ee',
    items: [
      {
        id: 'overview',
        label: 'Overview',
        desc: 'Consolidated research KPIs across papers, books, patents, funded projects, scholars guided, and priority follow-up alerts.',
      },
      {
        id: 'publications',
        label: 'Publications',
        desc: 'Journal publication volume, normalized Q1–Q4 / SCI / Scopus / UGC-CARE quality breakdown, and department comparisons.',
      },
      {
        id: 'books',
        label: 'Books',
        desc: 'Books and book chapters grouped by normalized academic publisher, ISBN completeness, and first-author vs co-author mix.',
      },
      {
        id: 'patents',
        label: 'Patents & IPR',
        desc: 'Filed, published, and granted patents & IPR records split by domestic vs international scope and grant conversion rates.',
      },
      {
        id: 'projects',
        label: 'Projects & Funding',
        desc: 'Sanctioned grants, research proposals, and deduplicated funding totals grouped by normalized funding agencies.',
      },
      {
        id: 'guidance',
        label: 'Research Guidance',
        desc: 'Ph.D. and PG research supervision load, active scholars, and thesis guidance distribution across faculty.',
      },
      {
        id: 'conferences',
        label: 'Conferences & Awards',
        desc: 'Paper presentations, FDPs, workshops, invited talks, and institutional awards categorized by level and activity type.',
      },
      {
        id: 'pipeline',
        label: 'Innovation Pipeline',
        desc: 'Tracks how faculty research converts from publications into patents, IPR filings, and externally funded projects.',
      },
    ],
  },
  {
    title: 'Performance',
    accent: '#34d399',
    items: [
      {
        id: 'faculty-performance',
        label: 'Faculty Performance',
        desc: 'Individual faculty rankings, multi-dimensional research output profiles, and year-over-year productivity trajectories.',
      },
      {
        id: 'department-performance',
        label: 'Department Performance',
        desc: 'Department-level research participation, funding concentration, and per-faculty publication benchmarks.',
      },
      {
        id: 'school-performance',
        label: 'School Performance',
        desc: 'Cross-school comparison of total research output, sanctioned funding, active researcher share, and growth.',
      },
      {
        id: 'teaching-balance',
        label: 'Teaching vs Research',
        desc: 'Four-quadrant scatter analysis comparing teaching workload/feedback scores against research output scores.',
      },
    ],
  },
  {
    title: 'Administration',
    accent: '#fbbf24',
    items: [
      {
        id: 'completion',
        label: 'Appraisal Completion',
        desc: 'End-to-end appraisal funnel tracking draft, submitted, under-review, and VC-finalized completion percentages.',
      },
      {
        id: 'data-quality',
        label: 'Data Quality',
        desc: 'Audits missing ISSNs/ISBNs, unindexed entries, duplicate titles, and incomplete metadata to keep NAAC/NIRF data clean.',
      },
    ],
  },
]

export function findAnalyticsNavMeta(pageId) {
  for (const group of ANALYTICS_NAV_GROUPS) {
    for (const item of group.items) {
      if (item.id === pageId) {
        return {
          group: group.title,
          accent: group.accent,
          label: item.label,
          desc: item.desc,
        }
      }
    }
  }
  return null
}

function SidebarHoverTooltip({ tip }) {
  if (!tip || typeof document === 'undefined') return null
  const clampedTop = Math.max(18, Math.min(window.innerHeight - 96, tip.top))
  return createPortal(
    <div
      role="tooltip"
      style={{
        position: 'fixed',
        left: tip.left,
        top: clampedTop,
        transform: 'translateY(-50%)',
        zIndex: 1600,
        maxWidth: 275,
        padding: '10px 13px',
        borderRadius: 11,
        background: '#0f172a',
        border: `1px solid ${tip.accent ? `${tip.accent}66` : 'rgba(129,140,248,0.4)'}`,
        boxShadow: '0 16px 40px rgba(0,0,0,0.55)',
        pointerEvents: 'none',
      }}
    >
      <div style={{
        fontSize: 9.5, fontWeight: 700, letterSpacing: 0.7, textTransform: 'uppercase',
        color: tip.accent || '#818cf8', marginBottom: 3,
      }}>
        {tip.group}
      </div>
      <div style={{ fontSize: 12.5, fontWeight: 700, color: '#f8fafc', marginBottom: 4 }}>
        {tip.label}
      </div>
      <div style={{ fontSize: 11.5, lineHeight: 1.45, color: '#cbd5e1' }}>
        {tip.desc}
      </div>
    </div>,
    document.body
  )
}

export default function Sidebar({ activePage, onPageSelect, mobileOpen, onMobileClose, user, onLogout }) {
  const [collapsed, setCollapsed] = useState({})
  const [hoverTip, setHoverTip] = useState(null)
  const toggle = (t) => setCollapsed((p) => ({ ...p, [t]: !p[t] }))

  const showTip = (e, group, item) => {
    if (!item?.desc) return
    const rect = e.currentTarget.getBoundingClientRect()
    setHoverTip({
      left: rect.right + 10,
      top: rect.top + rect.height / 2,
      group: group.title,
      accent: group.accent,
      label: item.label,
      desc: item.desc,
    })
  }

  return (
    <>
      <aside className={`analytics-sidebar${mobileOpen ? ' open' : ''}`}>

        {/* ── Brand ── */}
        <div className="sidebar-brand">
          <div className="brand-icon-wrap" aria-hidden="true">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none"
              stroke="#fff" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M22 10v6M2 10l10-5 10 5-10 5z" />
              <path d="M6 12v5c3 3 9 3 12 0v-5" />
            </svg>
          </div>
          <div className="brand-text">
            <h2>Faculty Analytics</h2>
            <span>Appraisal Intelligence</span>
          </div>
          <button className="mobile-close" onClick={onMobileClose} aria-label="Close menu">
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none"
              stroke="currentColor" strokeWidth="2.5" strokeLinecap="round">
              <path d="M18 6L6 18M6 6l12 12" />
            </svg>
          </button>
        </div>

        {/* ── Nav ── */}
        <nav className="sidebar-nav" aria-label="Dashboard navigation" onScroll={() => setHoverTip(null)}>
          {ANALYTICS_NAV_GROUPS.map((group) => {
            const isCollapsed = collapsed[group.title]
            return (
              <div key={group.title} className="nav-group">
                <button
                  type="button"
                  className="nav-group-title"
                  onClick={() => toggle(group.title)}
                  aria-expanded={!isCollapsed}
                >
                  <span>{group.title}</span>
                  <svg width="10" height="10" viewBox="0 0 24 24" fill="none"
                    stroke="currentColor" strokeWidth="2.5" strokeLinecap="round"
                    strokeLinejoin="round" aria-hidden="true"
                    style={{ transform: isCollapsed ? 'rotate(-90deg)' : 'rotate(0deg)', transition: 'transform 0.2s', flexShrink: 0 }}>
                    <path d="M6 9l6 6 6-6" />
                  </svg>
                </button>

                {!isCollapsed && (
                  <ul className="nav-list">
                    {group.items.map((item) => {
                      const active = activePage === item.id
                      return (
                        <li key={item.id}>
                          <button
                            type="button"
                            className={`nav-item${active ? ' active' : ''}`}
                            onClick={() => { setHoverTip(null); onPageSelect(item.id); onMobileClose() }}
                            onMouseEnter={(e) => showTip(e, group, item)}
                            onMouseLeave={() => setHoverTip(null)}
                            onFocus={(e) => showTip(e, group, item)}
                            onBlur={() => setHoverTip(null)}
                            aria-current={active ? 'page' : undefined}
                          >
                            <span className="nav-icon">{ICONS[item.id]}</span>
                            <span className="nav-label">{item.label}</span>
                          </button>
                        </li>
                      )
                    })}
                  </ul>
                )}
              </div>
            )
          })}
        </nav>

        {/* ── Footer ── */}
        <div className="sidebar-footer" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {user?.email && (
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
              <div style={{ minWidth: 0 }}>
                <div style={{ fontSize: 11, fontWeight: 700, color: 'var(--text-1)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {user.full_name || user.email}
                </div>
                <div style={{ fontSize: 9.5, color: '#a5b4fc', textTransform: 'uppercase', fontWeight: 700 }}>
                  {user.appraisal_role || user.role || 'Authorized'}
                  {user.auth_provider === 'keycloak' ? ' · SSO' : ''}
                </div>
                {user.scope && user.scope !== 'all' && (
                  <div
                    title={`Confidentiality scope enforced by Super Admin: ${user.scope_label || user.scope}`}
                    style={{
                      marginTop: 4, display: 'inline-block', fontSize: 9.5, fontWeight: 700,
                      color: '#fcd34d', background: 'rgba(245,158,11,0.14)',
                      border: '1px solid rgba(245,158,11,0.35)', borderRadius: 999,
                      padding: '1px 7px',
                    }}
                  >
                    Scope: {user.scope_label || user.scope}
                  </div>
                )}
              </div>
              {onLogout && (
                <button
                  type="button"
                  onClick={onLogout}
                  style={{
                    padding: '4px 8px', borderRadius: 6, fontSize: 10, fontWeight: 700,
                    background: 'var(--red-dim)', border: '1px solid rgba(239,68,68,0.3)', color: '#fca5a5',
                    flexShrink: 0,
                  }}
                >
                  Sign Out
                </button>
              )}
            </div>
          )}
          <div className="system-status">
            <span className="status-dot online" />
            <span>Live Database Sync</span>
          </div>
        </div>
      </aside>

      <SidebarHoverTooltip tip={hoverTip} />

      {mobileOpen && (
        <div className="sidebar-backdrop" onClick={onMobileClose} aria-hidden="true" />
      )}
    </>
  )
}
