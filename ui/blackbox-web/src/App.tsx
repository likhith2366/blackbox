import { api } from './api'
import { AskRedirect, ChatPage } from './pages/Chat'
import { ConnectionsPage } from './pages/Connections'
import { NewInvestigationPage } from './pages/NewInvestigation'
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
  else if (page === 'ask' && id) body = <AskRedirect key={id} runId={id} />
  else if (page === 'chat') body = <ChatPage key={id ?? 'new'} sid={id} />
  else if (page === 'new') body = <NewInvestigationPage />
  else if (page === 'connections') body = <ConnectionsPage />
  else body = <IncidentsPage />
  const tab = (k: string) => (k === 'incidents' ? !page || page === 'i' || page === 'job' : page === k || (k === 'chat' && page === 'ask'))
  return (
    <>
      <header className="topbar">
        <div className="topbar-inner">
          <a className="brand" href={link.home()}>
            <span className="brand-mark">B</span> BlackBox
          </a>
          <nav className="nav">
            <a href={link.home()} className={tab('incidents') ? 'active' : ''}>
              Incidents
            </a>
            <a href={link.chat()} className={tab('chat') ? 'active' : ''}>
              Ask BlackBox
            </a>
            <a href={link.newInvestigation()} className={tab('new') ? 'active' : ''}>
              New investigation
            </a>
            <a href={link.connections()} className={tab('connections') ? 'active' : ''}>
              Connections
            </a>
          </nav>
          <Health />
        </div>
      </header>
      <main className={page === 'chat' ? 'main-chat' : ''}>{body}</main>
    </>
  )
}
