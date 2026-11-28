import { useCallback, useEffect, useState } from 'react'
import type { ReactNode } from 'react'

// ------------------------------------------------------------------ routing (hash based: #/, #/i/<run>, #/job/<id>, #/ask/<run>)
export function useHash(): string[] {
  const read = () => window.location.hash.replace(/^#\/?/, '').split('/').filter(Boolean).map(decodeURIComponent)
  const [parts, setParts] = useState(read)
  useEffect(() => {
    const on = () => {
      setParts(read())
      window.scrollTo(0, 0)
    }
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])
  return parts
}

export const link = {
  home: () => '#/',
  investigation: (runId: string) => `#/i/${encodeURIComponent(runId)}`,
  job: (jobId: string) => `#/job/${encodeURIComponent(jobId)}`,
  ask: (runId: string) => `#/ask/${encodeURIComponent(runId)}`,
  chat: (sid?: string) => (sid ? `#/chat/${encodeURIComponent(sid)}` : '#/chat'),
  newInvestigation: () => '#/new',
  connections: () => '#/connections',
}

// ------------------------------------------------------------------ data loading
export function useLoad<T>(fn: () => Promise<T>, deps: unknown[], refreshMs?: number) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const load = useCallback(fn, deps)
  const reload = useCallback(() => {
    load()
      .then((d) => {
        setData(d)
        setError(null)
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setLoading(false))
  }, [load])
  useEffect(() => {
    setLoading(true)
    reload()
    if (!refreshMs) return
    const t = window.setInterval(reload, refreshMs)
    return () => window.clearInterval(t)
  }, [reload, refreshMs])
  return { data, error, loading, reload }
}

// ------------------------------------------------------------------ formatting
export function ago(iso: string | null | undefined): string {
  if (!iso) return ''
  const s = (Date.now() - new Date(iso).getTime()) / 1000
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)} min ago`
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`
  const d = Math.floor(s / 86400)
  return d === 1 ? 'yesterday' : `${d} days ago`
}

export function when(iso: string | null | undefined): string {
  if (!iso) return '—'
  return new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
}

export function duration(s: number | null | undefined): string {
  if (!s) return '—'
  return s < 60 ? `${Math.round(s)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`
}

/** "[SEV2] payment-svc: requests failing — caused by …" -> parts */
export function splitTitle(title: string): { symptom: string; cause: string | null } {
  const t = title.replace(/^\[SEV\d\]\s*/, '')
  const i = t.indexOf(' — ')
  return i < 0 ? { symptom: t, cause: null } : { symptom: t.slice(0, i), cause: t.slice(i + 3) }
}

// ------------------------------------------------------------------ small components
export function Sev({ level }: { level: string }) {
  const n = (level || 'SEV3').toLowerCase()
  const label = { sev1: 'Critical', sev2: 'Major', sev3: 'Minor' }[n] ?? level
  return <span className={`chip ${n}`}>{label}</span>
}

export function StateChip({ state }: { state: string }) {
  if (state === 'cause_found') return <span className="chip ok">Cause found</span>
  if (state === 'no_cause') return <span className="chip warn">No cause found</span>
  return <span className="chip bad">Failed</span>
}

export function Loading({ what }: { what: string }) {
  return (
    <div className="row muted" style={{ padding: '24px 0' }}>
      <div className="spinner" /> Loading {what}…
    </div>
  )
}

export function ErrorBox({ children }: { children: ReactNode }) {
  return <div className="error">{children}</div>
}
