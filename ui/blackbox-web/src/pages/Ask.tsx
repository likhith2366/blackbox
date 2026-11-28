import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import type { ChatSession, Turn } from '../api'
import { ErrorBox, link, Loading, splitTitle, useLoad } from '../ui'

const SUGGESTIONS = [
  'What changed shortly before this incident?',
  'Which service is the root cause, and why?',
  'What do the error logs say?',
  'How do I fix it?',
]

function Verdict({ t }: { t: Turn }) {
  const v = t.verification?.verdict
  if (!v) return null
  const map: Record<string, [string, string]> = {
    verified: ['ok', 'Checked against the evidence'],
    'partly verified': ['warn', 'Partly checked against the evidence'],
    'not verified': ['bad', 'Not backed by evidence'],
    'no evidence': ['neutral', 'No evidence needed'],
  }
  const [tone, label] = map[v] ?? ['neutral', v]
  return <span className={`chip ${tone}`}>{label}</span>
}

export function AskPage({ runId }: { runId: string }) {
  const inv = useLoad(() => api.investigation(runId), [runId])
  const [sess, setSess] = useState<ChatSession | null>(null)
  const [turns, setTurns] = useState<Turn[]>([])
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const end = useRef<HTMLDivElement>(null)

  useEffect(() => {
    end.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [turns, busy])

  const ask = async (q: string) => {
    if (!q.trim() || busy) return
    setBusy(true)
    setErr(null)
    setText('')
    setTurns((t) => [...t, { role: 'user', text: q, citations: [], confidence: null, verification: null, seconds: 0 }])
    try {
      const s = sess ?? (await api.chatStart(runId))
      if (!sess) setSess(s)
      const r = await api.chatAsk(s.session_id, q)
      setTurns(r.session.turns)
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const title = inv.data ? splitTitle(inv.data.title).symptom : ''
  return (
    <div className="page" style={{ maxWidth: 820 }}>
      <p className="small" style={{ marginBottom: 16 }}>
        <a href={link.investigation(runId)}>← Back to the incident</a>
      </p>
      <div className="page-head">
        <div>
          <h1>Ask about this incident</h1>
          <p className="sub">{title || 'Loading…'}</p>
        </div>
      </div>
      {inv.loading && !inv.data && <Loading what="the incident" />}

      <div className="chat">
        {turns.length === 0 && (
          <div className="card">
            <p>
              Ask anything about this incident. Answers use only the evidence this investigation collected, and each answer
              is checked against that evidence.
            </p>
            <div className="suggest">
              {SUGGESTIONS.map((s) => (
                <button key={s} onClick={() => ask(s)} disabled={busy}>
                  {s}
                </button>
              ))}
            </div>
          </div>
        )}
        {turns.map((t, i) => (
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
            <div className="spinner" /> Thinking… (about 30–90 seconds)
          </div>
        )}
        <div ref={end} />
      </div>

      {err && <div style={{ marginTop: 14 }}><ErrorBox>{err}</ErrorBox></div>}
      <form
        className="composer"
        onSubmit={(e) => {
          e.preventDefault()
          void ask(text)
        }}
      >
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Ask a question…" disabled={busy} />
        <button className="btn primary" disabled={busy || !text.trim()}>
          Ask
        </button>
      </form>
    </div>
  )
}
