import { useState } from 'react'
import { api } from '../api'
import type { Change, Detail, JiraFiled } from '../api'
import { duration, ErrorBox, link, Loading, Sev, splitTitle, StateChip, useLoad, when } from '../ui'

function JiraButton({ runId, filed }: { runId: string; filed: JiraFiled | null }) {
  const [done, setDone] = useState<JiraFiled | null>(filed)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  if (done)
    return (
      <a className="btn" href={done.url} target="_blank" rel="noreferrer" title={done.summary}>
        {done.key} in Jira ↗
      </a>
    )
  return (
    <>
      <button
        className="btn"
        disabled={busy}
        onClick={() => {
          setBusy(true)
          setErr(null)
          api
            .fileToJira(runId)
            .then(setDone)
            .catch((e: Error) => setErr(e.message))
            .finally(() => setBusy(false))
        }}
      >
        {busy ? 'Filing…' : 'File to Jira'}
      </button>
      {err && <span className="error small">{err}</span>}
    </>
  )
}

function ChangeLines({ c }: { c: Change }) {
  if (!c.lines.length) return null
  return (
    <div className="diff">
      {c.lines.map((f) => (
        <div key={f.file}>
          <div className="diff-file">{f.file}</div>
          {f.changes.map((ch, i) => {
            const m = ch.match(/^(.+?): (.+) -> (.+)$/)
            if (m)
              return (
                <div className="diff-row" key={i}>
                  <span className="key">{m[1]}</span>
                  <span className="old">{m[2]}</span>
                  <span className="muted">→</span>
                  <span className="new">{m[3]}</span>
                </div>
              )
            return (
              <div className="diff-line" key={i} style={{ color: ch.startsWith('+') ? 'var(--green)' : 'var(--red)' }}>
                {ch}
              </div>
            )
          })}
        </div>
      ))}
    </div>
  )
}

function ChangeCard({ c, ticket, ticketUrl }: { c: Change; ticket?: string | null; ticketUrl?: string | null }) {
  const facts: [string, string | null][] = [
    ['Service', c.service],
    ['Version', c.version],
    ['Deployment', c.deploy],
    ['Build', c.build],
    ['Commit', c.commit],
  ]
  return (
    <div className="card">
      <h2>The change behind it</h2>
      {c.commit_title && <p style={{ fontWeight: 500, marginBottom: 12 }}>{c.commit_title}</p>}
      <div className="facts">
        {facts
          .filter(([, v]) => v)
          .map(([k, v]) => (
            <div className="fact" key={k}>
              <div className="label">{k}</div>
              <div className="value mono">{v}</div>
            </div>
          ))}
      </div>
      {ticket && (
        <p className="small" style={{ marginTop: 14 }}>
          Requested in{' '}
          {ticketUrl ? (
            <a href={ticketUrl} target="_blank" rel="noreferrer">
              {ticket} ↗
            </a>
          ) : (
            <span className="mono">{ticket}</span>
          )}
        </p>
      )}
      {c.settings_changed && (
        <div className="callout info" style={{ marginTop: 14 }}>
          Settings changed at this deployment: <code>{c.settings_changed}</code>
        </div>
      )}
      <ChangeLines c={c} />
      {c.code_check.map((w, i) => (
        <div className="callout warn" key={i} style={{ marginTop: 12 }}>
          <strong>Code check:</strong> {w}
        </div>
      ))}
    </div>
  )
}

function Body({ d }: { d: Detail }) {
  const { symptom } = splitTitle(d.title)
  return (
    <>
      <div className="page-head">
        <div className="title-block">
          <div className="row" style={{ marginBottom: 8 }}>
            <Sev level={d.severity} />
            <StateChip state={d.state} />
            <span className="muted small">
              {when(d.when)} · {d.incident_id}
            </span>
          </div>
          <h1>{symptom}</h1>
          {d.cause && <div className="cause-line">Caused by {d.cause.service}</div>}
        </div>
        <div className="row">
          <JiraButton runId={d.run_id} filed={d.jira} />
          <a className="btn primary" href={link.ask(d.run_id)}>
            Ask a question
          </a>
        </div>
      </div>

      <div className="card">
        <h2>What failed</h2>
        <div className="facts">
          <div className="fact">
            <div className="label">Service</div>
            <div className="value">{d.what_failed.service}</div>
          </div>
          <div className="fact">
            <div className="label">Symptom</div>
            <div className="value">{d.what_failed.symptom}</div>
          </div>
          <div className="fact" style={{ gridColumn: 'span 2' }}>
            <div className="label">Alert</div>
            <div className="value" title={d.what_failed.rule}>{d.what_failed.alert}</div>
          </div>
          <div className="fact">
            <div className="label">Fired</div>
            <div className="value">{when(d.what_failed.fired_at)}</div>
          </div>
        </div>
      </div>

      {d.state === 'cause_found' && d.cause && (
        <>
          <div className="card">
            <h2>Why it happened</h2>
            <p style={{ fontSize: 16 }}>{d.cause.explanation}</p>
            <p className="muted small" style={{ marginTop: 8 }}>
              BlackBox's diagnosis ({d.cause.confidence} confidence), accepted because a change, the mechanism and the
              failure are each backed by evidence below.
            </p>
          </div>
          {d.change && <ChangeCard c={d.change} ticket={d.related_ticket} ticketUrl={d.related_ticket_url} />}
          {d.fix && d.fix.length > 0 && (
            <div className="card">
              <h2>How to fix it</h2>
              <ol className="fix">
                {d.fix.map((f, i) => (
                  <li key={i}>{f}</li>
                ))}
              </ol>
              <p className="muted small" style={{ marginTop: 10 }}>
                Suggested from the evidence; not tested. Review before applying.
              </p>
            </div>
          )}
          {d.evidence && d.evidence.length > 0 && (
            <div className="card">
              <h2>Evidence</h2>
              {d.evidence.map((e) => (
                <div className="ev" key={e.id}>
                  <div>
                    <div className="kind">{e.kind}</div>
                    <div className="meta">{e.service}</div>
                  </div>
                  <div>
                    <div className="text">{e.text}</div>
                    <div className="meta">
                      {when(e.time)} · <span className="mono">{e.id}</span>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </>
      )}

      {d.state === 'no_cause' && (
        <div className="card">
          <h2>Why no cause was named</h2>
          <ul style={{ margin: 0, paddingLeft: 20 }}>
            {(d.why_no_cause ?? []).map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
          {d.next_step && (
            <p style={{ marginTop: 12 }}>
              <strong>Suggested next check:</strong> {d.next_step}
            </p>
          )}
          <p className="muted small" style={{ marginTop: 10 }}>
            BlackBox only names a cause when the evidence supports it, rather than guessing.
          </p>
        </div>
      )}

      {d.state === 'failed' && (
        <div className="card">
          <h2>What went wrong</h2>
          <p>{d.failure}</p>
        </div>
      )}

      <div className="card">
        <details className="tech">
          <summary>Technical details</summary>
          <div className="small muted">
            <p>
              Run <span className="mono">{d.run_id}</span> · took {duration(d.duration_s)}
            </p>
            {d.error && <p className="mono" style={{ marginTop: 6 }}>{d.error}</p>}
            <p style={{ marginTop: 8 }}>
              <a href={api.exportUrl(d.run_id)}>Download the full investigation record (JSON)</a>
            </p>
          </div>
        </details>
      </div>
    </>
  )
}

export function InvestigationPage({ runId }: { runId: string }) {
  const st = useLoad(() => api.investigation(runId), [runId])
  return (
    <div className="page">
      <p className="small" style={{ marginBottom: 16 }}>
        <a href={link.home()}>← All incidents</a>
      </p>
      {st.error && <ErrorBox>Could not load this investigation: {st.error}</ErrorBox>}
      {st.loading && !st.data && <Loading what="the investigation" />}
      {st.data && <Body d={st.data} />}
    </div>
  )
}
