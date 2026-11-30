import { useState } from 'react'
import { api } from '../api'
import type { Rule } from '../api'
import { ago, ErrorBox, link, Loading, useLoad } from '../ui'

export function NewInvestigationPage() {
  const alerts = useLoad(() => api.alerts(), [], 15000)
  const rules = useLoad(() => api.rules(), [])
  const snaps = useLoad(() => api.snapshotIncidents(), [])
  const [busy, setBusy] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [standard, setStandard] = useState(false)

  const go = (key: string, fn: () => Promise<{ job_id: string; run_id?: string | null }>) => {
    setBusy(key)
    setErr(null)
    fn()
      .then((r) => (window.location.hash = r.run_id ? link.investigation(r.run_id) : link.job(r.job_id)))
      .catch((e: Error) => {
        setErr(e.message)
        setBusy(null)
      })
  }
  const firing = new Set((alerts.data?.alerts ?? []).map((a) => `${a.service}|${a.symptom}`))
  const monitoring = alerts.data?.monitoring

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>New investigation</h1>
          <p className="sub">Choose what to investigate. BlackBox reads the evidence and reports the cause and a fix.</p>
        </div>
      </div>
      {err && <div style={{ marginBottom: 16 }}><ErrorBox>{err}</ErrorBox></div>}

      <div className="section">
        <div className="section-title">Live shop</div>
        {alerts.loading && !alerts.data ? (
          <Loading what="monitoring" />
        ) : !monitoring ? (
          <div className="empty">Monitoring is not running. Start the demo stack to investigate live alerts.</div>
        ) : (
          <div className="list">
            {(rules.data ?? []).map((r: Rule) => {
              const on = firing.has(`${r.service}|${r.symptom}`)
              const a = alerts.data?.alerts.find((x) => x.service === r.service && x.symptom === r.symptom)
              return (
                <div key={r.rule} className="item" style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
                  <span className={on ? 'pulse' : 'dot off'} style={on ? undefined : { width: 10, height: 10, margin: 0 }} />
                  <div>
                    <div className="item-title">
                      {r.service}: {r.symptom}
                    </div>
                    <div className="muted small">
                      {r.description}
                      {on && a ? ` · firing since ${ago(a.since)}` : ' · not firing'}
                    </div>
                  </div>
                  <span className="spacer" />
                  <button className={`btn${on ? ' primary' : ''}`} disabled={!on || !!busy} onClick={() => go(r.rule, () => api.investigate(r.rule))}>
                    {busy === r.rule ? 'Starting…' : 'Investigate'}
                  </button>
                </div>
              )
            })}
          </div>
        )}
        <p className="muted small" style={{ marginTop: 8 }}>
          An alert can be investigated once it has fired; BlackBox then looks at the 5 minutes before it.
        </p>
      </div>

      <details className="section">
        <summary className="muted small" style={{ cursor: 'pointer' }}>Saved test incidents (frozen evidence, for testing)</summary>
        {snaps.loading && !snaps.data && <Loading what="saved incidents" />}
        <div className="list" style={{ marginTop: 10 }}>
          {(snaps.data ?? []).map((s) => (
            <div key={s.incident_id} className="item" style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
              <span className="chip neutral">{s.incident_id}</span>
              <div>
                <div className="item-title">{s.alert.title}</div>
                <div className="muted small">Frozen evidence captured on {new Date(s.alert.fired_at).toLocaleDateString()}</div>
              </div>
              <span className="spacer" />
              <button className="btn" disabled={!!busy} onClick={() => go(s.incident_id, () => api.investigateSnapshot(s.incident_id, standard))}>
                {busy === s.incident_id ? 'Starting…' : 'Investigate'}
              </button>
            </div>
          ))}
        </div>
      </details>

      <details className="section">
        <summary className="muted small" style={{ cursor: 'pointer' }}>Options</summary>
        <label className="row small" style={{ marginTop: 10, cursor: 'pointer' }}>
          <input type="checkbox" checked={standard} onChange={(e) => setStandard(e.target.checked)} />
          For saved test incidents, use the original evaluated settings instead of the improved ones
        </label>
      </details>
    </div>
  )
}
