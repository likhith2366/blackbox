import { api } from '../api'
import { ErrorBox, Loading, useLoad, when } from '../ui'

const NAMES: Record<string, [string, string]> = {
  logs: ['Logs', 'Grafana Loki'],
  metrics: ['Metrics', 'Prometheus'],
  traces: ['Traces', 'Grafana Tempo'],
  deployments: ['Deployments', 'Deployment records'],
  builds: ['Builds', 'Build records and Jenkins'],
  commits: ['Code changes', 'Git repository'],
  configs: ['Configuration', 'Git repository'],
  tickets: ['Tickets', 'Jira'],
}

function tone(status: string): ['on' | 'off' | 'bad', string] {
  const s = status.toLowerCase()
  if (s === 'live' || s === 'ok' || s === 'connected') return ['on', 'Connected']
  if (s.includes('not configured')) return ['off', 'Not set up']
  return ['bad', 'Not reachable']
}

export function ConnectionsPage() {
  const health = useLoad(() => api.health(), [], 15000)
  const src = useLoad(() => api.sources(), [], 30000)
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Connections</h1>
          <p className="sub">What BlackBox can read. It only reads; it never changes anything in these systems.</p>
        </div>
        <button className="btn" onClick={() => src.reload()}>
          Check again
        </button>
      </div>

      <div className="card">
        <div className="row">
          <span className={`dot ${health.data?.ok ? 'on' : 'off'}`} />
          <div>
            <div style={{ fontWeight: 600 }}>Model</div>
            <div className="muted small">
              {health.data?.ok ? `${health.data.model} running locally on this computer (Ollama)` : 'BlackBox API not reachable'}
            </div>
          </div>
        </div>
      </div>

      <div className="section">
        <div className="section-title">Evidence sources</div>
        {src.error && <ErrorBox>{src.error}</ErrorBox>}
        {src.loading && !src.data && <Loading what="sources" />}
        <div className="conn-grid">
          {(src.data?.sources ?? []).map((s) => {
            const [t, label] = tone(s.status)
            const [name, system] = NAMES[s.source] ?? [s.source, '']
            return (
              <div key={s.source} className="card conn" title={s.detail}>
                <div className="row">
                  <span className={`dot ${t === 'bad' ? 'bad' : t}`} />
                  <span style={{ fontWeight: 600 }}>{name}</span>
                  <span className="spacer" />
                  <span className={`chip ${t === 'on' ? 'ok' : t === 'bad' ? 'bad' : 'neutral'}`}>{label}</span>
                </div>
                <div className="muted small" style={{ marginTop: 6 }}>{system}</div>
              </div>
            )
          })}
        </div>
        {src.data && <p className="muted small" style={{ marginTop: 10 }}>Checked {when(src.data.checked_at)}</p>}
      </div>
    </div>
  )
}
