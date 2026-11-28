import { api } from './api'
import { AskPage } from './pages/Ask'
import { IncidentsPage } from './pages/Incidents'
import { InvestigationPage } from './pages/Investigation'
import { JobPage } from './pages/Job'
import { link, useHash, useLoad } from './ui'

function Health() {
  const h = useLoad(() => api.health(), [], 15000)
  const a = useLoad(() => api.alerts(), [], 30000)
  return (
    <div className="health">
      <span>
        <span className={`dot ${h.data?.ok ? 'on' : 'off'}`} />
        {h.data?.ok ? `Model ${h.data.model ?? ''}` : 'BlackBox offline'}
      </span>
      <span>
        <span className={`dot ${a.data?.monitoring ? 'on' : 'off'}`} />
        {a.data?.monitoring ? 'Monitoring on' : 'Monitoring off'}
      </span>
    </div>
  )
}

export default function App() {
  const [page, id] = useHash()
  let body
  if (page === 'i' && id) body = <InvestigationPage key={id} runId={id} />
  else if (page === 'job' && id) body = <JobPage key={id} jobId={id} />
  else if (page === 'ask' && id) body = <AskPage key={id} runId={id} />
  else body = <IncidentsPage />
  return (
    <>
      <header className="topbar">
        <div className="topbar-inner">
          <a className="brand" href={link.home()}>
            <span className="brand-mark">B</span> BlackBox
          </a>
          <nav className="nav">
            <a href={link.home()} className={!page || page === 'i' || page === 'job' ? 'active' : ''}>
              Incidents
            </a>
          </nav>
          <Health />
        </div>
      </header>
      <main>{body}</main>
    </>
  )
}
