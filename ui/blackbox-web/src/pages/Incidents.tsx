import { useState } from 'react'
import { api } from '../api'
import type { FiringAlert, ListItem } from '../api'
import { ago, ErrorBox, link, Loading, Sev, splitTitle, StateChip, useLoad } from '../ui'

function AlertRow({ a }: { a: FiringAlert }) {
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const done = a.investigation
  const start = (again = false) => {
    setBusy(true)
    setErr(null)
    api
      .investigate(a.rule, again)
      .then((r) => (window.location.hash = r.run_id ? link.investigation(r.run_id) : link.job(r.job_id)))
      .catch((e: Error) => {
        setErr(e.message)
        setBusy(false)
      })
  }
  return (
    <div className={`alert-card${a.firing ? '' : ' stopped'}`}>
      <span className={`pulse${a.firing ? '' : ' quiet'}`} />
      <div>
        <div style={{ fontWeight: 600 }}>
          {a.service}: {a.symptom}
        </div>
        <div className="muted small">
          {a.firing
            ? `Firing since ${ago(a.since)}`
            : `Stopped ${ago(a.ended)} · was firing for ${Math.max(1, Math.round((Date.parse(a.ended ?? a.since) - Date.parse(a.since)) / 60000))} min`}{' '}
          · {a.condition}
        </div>
        {done && (
          <div className="small" style={{ marginTop: 4 }}>
            <span className="chip ok">{done.status === 'completed' ? 'Already investigated' : 'Being investigated'}</span>{' '}
            <button className="link muted small" disabled={busy} onClick={() => start(true)}>
              investigate again
            </button>
          </div>
        )}
        {err && <div className="error small" style={{ marginTop: 8 }}>{err}</div>}
      </div>
      <div className="spacer" />
      {done ? (
        <a className="btn" href={done.run_id ? link.investigation(done.run_id) : link.job(done.job_id)}>
          {done.run_id ? 'View result' : 'View progress'}
        </a>
      ) : (
        <button className={`btn${a.firing ? ' primary' : ''}`} disabled={busy} onClick={() => start()}>
          {busy ? 'Starting…' : 'Investigate'}
        </button>
      )}
    </div>
  )
}

function Item({ it }: { it: ListItem }) {
  const { symptom, cause } = splitTitle(it.title)
  return (
    <a className="item" href={link.investigation(it.run_id)}>
      <div className="item-top">
        <Sev level={it.severity} />
        <span className="item-title">{symptom}</span>
        <StateChip state={it.state} />
        {it.jira && <span className="chip neutral">{it.jira.key}</span>}
        <span className="item-meta">{ago(it.when ?? it.saved_at)}</span>
      </div>
      <div className="item-cause">
        {it.state === 'cause_found' && cause ? cause.replace(/^caused by /, 'Cause: ') : it.line}
      </div>
    </a>
  )
}

const FILTERS = [
  { key: 'all', label: 'All' },
  { key: 'cause_found', label: 'Cause found' },
  { key: 'attention', label: 'Needs attention' },
] as const

export function IncidentsPage() {
  const alerts = useLoad(() => api.alerts(), [], 5000)
  const jobs = useLoad(() => api.jobs(), [], 5000)
  const [filter, setFilter] = useState<(typeof FILTERS)[number]['key']>('all')
  const [limit, setLimit] = useState(12)
  const list = useLoad(() => api.investigations(), [], 20000)

  const running = (jobs.data ?? []).filter((j) => ['queued', 'running', 'waiting_gpu'].includes(j.status))
  const items = (list.data ?? []).filter((i) =>
    filter === 'all' ? true : filter === 'cause_found' ? i.state === 'cause_found' : i.state !== 'cause_found',
  )

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Incidents</h1>
          <p className="sub">Alerts from the shop, and what BlackBox found when it investigated them.</p>
        </div>
      </div>

      <div className="section">
        <div className="section-title">
          <span>Firing now</span>
          {alerts.data?.monitoring && alerts.data.checked_at && (
            <span className="muted small" style={{ fontWeight: 400 }}>
              Checked automatically every {alerts.data.check_every_s ?? 15} s · last check{' '}
              {new Date(alerts.data.checked_at).toLocaleTimeString()}
            </span>
          )}
        </div>
        {alerts.loading && !alerts.data ? (
          <Loading what="alerts" />
        ) : alerts.data && !alerts.data.monitoring ? (
          <div className="empty">Monitoring is not running, so live alerts cannot be checked. Start the demo stack to see them here.</div>
        ) : (alerts.data?.alerts.length ?? 0) === 0 ? (
          <div className="empty">No alerts in the last 10 minutes. Everything looks healthy.</div>
        ) : alerts.data!.alerts.filter((a) => a.firing).length === 0 ? (
          <div className="empty">Nothing is firing right now. Everything looks healthy.</div>
        ) : (
          alerts.data!.alerts.filter((a) => a.firing).map((a) => <AlertRow key={a.rule} a={a} />)
        )}
      </div>

      {(alerts.data?.alerts ?? []).some((a) => !a.firing) && (
        <div className="section">
          <div className="section-title">
            <span>Recently stopped</span>
            <span className="muted small" style={{ fontWeight: 400 }}>
              fired in the last 10 minutes; you can still investigate them
            </span>
          </div>
          {alerts.data!.alerts.filter((a) => !a.firing).map((a) => (
            <AlertRow key={a.rule} a={a} />
          ))}
        </div>
      )}

      {running.length > 0 && (
        <div className="section">
          <div className="section-title">Being investigated</div>
          <div className="list">
            {running.map((j) => (
              <a key={j.job_id} className="item" href={link.job(j.job_id)}>
                <div className="item-top">
                  <div className="spinner" />
                  <span className="item-title">Investigation in progress</span>
                  <span className="item-meta">{j.status === 'waiting_gpu' ? 'waiting for the GPU' : j.status}</span>
                </div>
              </a>
            ))}
          </div>
        </div>
      )}

      <div className="section">
        <div className="section-title">
          <span>Investigations</span>
          <div className="tabs">
            {FILTERS.map((f) => (
              <button key={f.key} className={filter === f.key ? 'active' : ''} onClick={() => setFilter(f.key)}>
                {f.label}
              </button>
            ))}
          </div>
        </div>
        {list.error && <ErrorBox>Could not load investigations: {list.error}</ErrorBox>}
        {list.loading && !list.data ? (
          <Loading what="investigations" />
        ) : items.length === 0 ? (
          <div className="empty">No investigations yet. When an alert fires, press Investigate and the result appears here.</div>
        ) : (
          <div className="list">
            {items.slice(0, limit).map((it) => (
              <Item key={it.run_id} it={it} />
            ))}
          </div>
        )}
        <div className="row" style={{ marginTop: 14 }}>
          {items.length > limit && (
            <button className="btn" onClick={() => setLimit(limit + 20)}>
              Show more ({items.length - limit})
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
