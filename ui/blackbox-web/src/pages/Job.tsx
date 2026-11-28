import { useEffect } from 'react'
import { api } from '../api'
import { ErrorBox, link, useLoad } from '../ui'

export function JobPage({ jobId }: { jobId: string }) {
  const st = useLoad(() => api.job(jobId), [jobId], 3000)
  const j = st.data
  useEffect(() => {
    if (j?.status === 'completed' && j.run_id) window.location.hash = link.investigation(j.run_id)
  }, [j])
  const active = j && ['queued', 'waiting_gpu', 'running'].includes(j.status)
  return (
    <div className="page">
      <p className="small" style={{ marginBottom: 16 }}>
        <a href={link.home()}>← All incidents</a>
      </p>
      <div className="page-head">
        <div>
          <h1>Investigating…</h1>
          <p className="sub">BlackBox is reading the shop's metrics, logs, deployments and code. This usually takes 3–6 minutes.</p>
        </div>
      </div>
      {st.error && <ErrorBox>{st.error}</ErrorBox>}
      <div className="card">
        <ul className="steps">
          {(j?.steps ?? []).map((s, i, all) => {
            const last = i === all.length - 1
            return (
              <li key={i} className={last && active ? 'current' : ''}>
                {last && active ? <div className="spinner" /> : <span className="tick">✓</span>}
                {s}
              </li>
            )
          })}
          {!j && <li className="current"><div className="spinner" /> Starting</li>}
        </ul>
        {j?.status === 'failed' && (
          <div className="error" style={{ marginTop: 12 }}>
            The investigation stopped: {j.error}
            {j.run_id && (
              <>
                {' '}
                <a href={link.investigation(j.run_id)}>See what happened</a>
              </>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
