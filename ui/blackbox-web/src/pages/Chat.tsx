import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import type { ChatSession, ChatSummary, Turn } from '../api'
import { ago, ErrorBox, link, Loading, Sev, splitTitle, useLoad } from '../ui'

const SUGGESTIONS = [
  'What went wrong, in simple words?',
  'What changed shortly before this incident?',
  'Which service is the root cause, and why?',
  'How do I fix it?',
]

function Verdict({ t }: { t: Turn }) {
  const v = t.verification?.verdict
  if (!v) return null
  const map: Record<string, [string, string]> = {
    verified: ['ok', '✓ Checked against the evidence'],
    'partly verified': ['warn', 'Partly checked against the evidence'],
    'not verified': ['bad', 'Not backed by evidence'],
    'no evidence': ['neutral', 'No evidence needed'],
  }
  const [tone, label] = map[v] ?? ['neutral', v]
  return <span className={`chip ${tone}`}>{label}</span>
}

// ------------------------------------------------------------------ left: conversations
function Sidebar({ active, refreshKey }: { active?: string; refreshKey: number }) {
  const list = useLoad(() => api.chatList(), [refreshKey], 20000)
  return (
    <aside className="chat-side">
      <a className="btn primary" href={link.chat()} style={{ justifyContent: 'center' }}>
        + New conversation
      </a>
      <div className="chat-side-title">Conversations</div>
      {list.loading && !list.data && <div className="muted small">Loading…</div>}
      {(list.data ?? []).filter((c) => c.turns > 0 || c.session_id === active).map((c: ChatSummary) => (
        <a key={c.session_id} href={link.chat(c.session_id)} className={`chat-side-item${c.session_id === active ? ' active' : ''}`}>
          <div className="t">{c.title}</div>
          <div className="m">
            {c.turns} message{c.turns === 1 ? '' : 's'} · {ago(new Date(c.updated * 1000).toISOString())}
          </div>
        </a>
      ))}
      {list.data && list.data.filter((c) => c.turns > 0).length === 0 && <div className="muted small">No conversations yet.</div>}
    </aside>
  )
}

// ------------------------------------------------------------------ right: pick what to talk about
function Picker() {
  const inv = useLoad(() => api.investigations(), [])
  const snaps = useLoad(() => api.snapshotIncidents(), [])
  const [busy, setBusy] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const start = (key: string, fn: () => Promise<ChatSession>) => {
    setBusy(key)
    setErr(null)
    fn()
      .then((s) => (window.location.hash = link.chat(s.session_id)))
      .catch((e: Error) => {
        setErr(e.message)
        setBusy(null)
      })
  }
  return (
    <div className="chat-main">
      <div className="chat-hello">
        <div className="brand-mark big">B</div>
        <h1>Ask BlackBox</h1>
        <p className="muted">
          Pick an incident and ask anything about it: what broke, what changed, why, and how to fix it. Every answer is
          checked against the evidence.
        </p>
      </div>
      {err && <ErrorBox>{err}</ErrorBox>}
      <div className="section-title" style={{ marginTop: 8 }}>Recent incidents</div>
      {inv.loading && !inv.data && <Loading what="incidents" />}
      <div className="pick-grid">
        {(inv.data ?? []).slice(0, 8).map((i) => {
          const { symptom, cause } = splitTitle(i.title)
          return (
            <button key={i.run_id} className="pick" disabled={!!busy} onClick={() => start(i.run_id, () => api.chatStart(i.run_id))}>
              <div className="row" style={{ gap: 8 }}>
                <Sev level={i.severity} />
                <span className="muted small">{ago(i.when ?? i.saved_at)}</span>
                {busy === i.run_id && <div className="spinner" />}
              </div>
              <div className="pick-title">{symptom}</div>
              <div className="muted small">
                {i.state === 'cause_found' && cause ? cause.replace(/^caused by /, 'Cause: ') : i.line}
              </div>
            </button>
          )
        })}
      </div>
      {(snaps.data?.length ?? 0) > 0 && (
        <details style={{ marginTop: 18 }}>
          <summary className="muted small" style={{ cursor: 'pointer' }}>Saved test incidents ({snaps.data!.length})</summary>
          <div className="pick-grid" style={{ marginTop: 10 }}>
            {snaps.data!.map((s) => (
              <button
                key={s.incident_id}
                className="pick"
                disabled={!!busy}
                onClick={() => start(s.incident_id, () => api.chatStartSnapshot(s.incident_id))}
              >
                <div className="row" style={{ gap: 8 }}>
                  <span className="chip neutral">{s.incident_id}</span>
                  {busy === s.incident_id && <div className="spinner" />}
                </div>
                <div className="pick-title">{s.alert.title}</div>
              </button>
            ))}
          </div>
        </details>
      )}
    </div>
  )
}

// ------------------------------------------------------------------ right: the conversation
function Conversation({ sid, onChange }: { sid: string; onChange: () => void }) {
  const st = useLoad(() => api.chatGet(sid), [sid])
  const [turns, setTurns] = useState<Turn[] | null>(null)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const end = useRef<HTMLDivElement>(null)
  const shown = turns ?? st.data?.turns ?? []

  useEffect(() => {
    end.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [shown.length, busy])

  const ask = async (q: string) => {
    if (!q.trim() || busy) return
    setBusy(true)
    setErr(null)
    setText('')
    setTurns([...shown, { role: 'user', text: q, citations: [], confidence: null, verification: null, seconds: 0 }])
    try {
      const r = await api.chatAsk(sid, q)
      setTurns(r.session.turns)
      onChange()
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
      setTurns(shown)
    } finally {
      setBusy(false)
    }
  }

  const runId = st.data?.source?.run_id
  return (
    <div className="chat-main">
      <div className="chat-head">
        <div>
          <div className="pick-title" style={{ fontSize: 17 }}>{st.data?.title ?? 'Conversation'}</div>
          <div className="muted small">{st.data?.incident?.incident_id}</div>
        </div>
        {runId && (
          <a className="btn" href={link.investigation(runId)}>
            Open incident
          </a>
        )}
      </div>
      {st.error && <ErrorBox>{st.error}</ErrorBox>}
      {st.loading && !st.data && <Loading what="the conversation" />}

      <div className="chat">
        {st.data && shown.length === 0 && (
          <div className="msg bot">
            Hi! I have the evidence for this incident. What would you like to know?
            <div className="suggest">
              {SUGGESTIONS.map((s) => (
                <button key={s} onClick={() => void ask(s)} disabled={busy}>
                  {s}
                </button>
              ))}
            </div>
          </div>
        )}
        {shown.map((t, i) => (
          <div key={i} className={`msg ${t.role === 'user' ? 'user' : 'bot'}`}>
            {t.text}
            {t.role === 'assistant' && (
              <div className="foot">
                <Verdict t={t} />
                {t.citations.length > 0 && <span className="muted">Sources: {t.citations.slice(0, 4).join(', ')}</span>}
              </div>
            )}
          </div>
        ))}
        {busy && (
          <div className="msg bot row muted">
            <div className="spinner" /> Looking through the evidence… (about 30–90 seconds)
          </div>
        )}
        <div ref={end} />
      </div>

      {err && <div style={{ marginTop: 14 }}><ErrorBox>{err}</ErrorBox></div>}
      {(
        <form
          className="composer"
          onSubmit={(e) => {
            e.preventDefault()
            void ask(text)
          }}
        >
          <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Message BlackBox…" disabled={busy || !st.data} />
          <button className="btn primary" disabled={busy || !text.trim()}>
            Send
          </button>
        </form>
      )}
    </div>
  )
}

export function ChatPage({ sid }: { sid?: string }) {
  const [refresh, setRefresh] = useState(0)
  return (
    <div className="chat-layout">
      <Sidebar active={sid} refreshKey={refresh} />
      {sid ? <Conversation key={sid} sid={sid} onChange={() => setRefresh((n) => n + 1)} /> : <Picker />}
    </div>
  )
}

/** "Ask a question" on an incident page: open a conversation about that investigation. */
export function AskRedirect({ runId }: { runId: string }) {
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => {
    api
      .chatStart(runId)
      .then((s) => window.location.replace(link.chat(s.session_id)))
      .catch((e: Error) => setErr(e.message))
  }, [runId])
  return <div className="page">{err ? <ErrorBox>{err}</ErrorBox> : <Loading what="a new conversation" />}</div>
}
