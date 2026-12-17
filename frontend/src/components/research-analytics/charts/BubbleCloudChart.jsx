import { useState } from 'react'

const PALETTE = [
  '#6366f1', '#06b6d4', '#22c55e', '#f59e0b',
  '#a855f7', '#ec4899', '#14b8a6', '#3b82f6',
]

function cleanDisplayLabel(raw) {
  const s = String(raw || 'Not specified').trim()
  if (!s) return 'Not specified'
  return s.replace(/\s*\(No department mapped\)/gi, ' (School-level)')
}

export default function BubbleCloudChart({
  title,
  subtitle,
  rows = [],
  labelKey = 'label',
  valueKey = 'value',
  formatter = (value) => new Intl.NumberFormat('en-IN').format(value || 0),
  emptyMessage = 'No data available',
  maxItems = 20,
}) {
  const [expanded, setExpanded] = useState(false)

  const sorted = [...rows]
    .filter((row) => Number(row[valueKey] || 0) > 0)
    .sort((a, b) => Number(b[valueKey] || 0) - Number(a[valueKey] || 0))
    .slice(0, maxItems)

  if (!sorted.length) {
    return (
      <article className="chart-card bubble-chart-card">
        <div className="card-title">
          {subtitle && <span>{subtitle}</span>}
          <h2>{title}</h2>
        </div>
        <div className="chart-empty">{emptyMessage}</div>
      </article>
    )
  }

  const total = sorted.reduce((acc, row) => acc + Number(row[valueKey] || 0), 0) || 1
  const max = Math.max(...sorted.map((row) => Number(row[valueKey] || 0)), 1)
  const COLLAPSED_COUNT = 8
  const canExpand = sorted.length > COLLAPSED_COUNT
  const visibleRows = expanded ? sorted : sorted.slice(0, COLLAPSED_COUNT)
  const hiddenCount = sorted.length - COLLAPSED_COUNT

  return (
    <article className="chart-card bubble-chart-card" aria-label={`${title} ranked distribution chart`}>
      <div className="card-title" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 10 }}>
        <div style={{ minWidth: 0 }}>
          {subtitle && <span>{subtitle}</span>}
          <h2>{title}</h2>
        </div>
        <span className="ranked-dist-total">
          {sorted.length} {sorted.length === 1 ? 'group' : 'groups'}
        </span>
      </div>

      <div className="ranked-dist-list">
        {visibleRows.map((row, index) => {
          const value = Number(row[valueKey] || 0)
          const sharePct = (value / total) * 100
          const barPct = Math.max(4, (value / max) * 100)
          const color = PALETTE[index % PALETTE.length]
          const label = cleanDisplayLabel(row[labelKey])

          return (
            <div
              className="ranked-dist-row"
              key={`${label}-${index}`}
              title={`${label}: ${formatter(value)} (${sharePct.toFixed(1)}%)`}
            >
              <div className="ranked-dist-meta">
                <span className="ranked-dist-rank" style={{ background: `${color}22`, color, borderColor: `${color}44` }}>
                  {index + 1}
                </span>
                <span className="ranked-dist-label">{label}</span>
                <span className="ranked-dist-values">
                  <strong>{formatter(value)}</strong>
                  <em className="ranked-dist-pct">{sharePct.toFixed(1)}%</em>
                </span>
              </div>
              <div className="ranked-dist-track">
                <div
                  className="ranked-dist-fill"
                  style={{
                    width: `${barPct}%`,
                    background: `linear-gradient(90deg, ${color}, color-mix(in srgb, ${color} 72%, #ffffff 28%))`,
                  }}
                />
              </div>
            </div>
          )
        })}
      </div>

      {canExpand && (
        <button
          type="button"
          className="ranked-dist-toggle"
          onClick={() => setExpanded((prev) => !prev)}
        >
          {expanded ? 'Show top 8 only' : `Show ${hiddenCount} more categories`}
        </button>
      )}
    </article>
  )
}
