// BlackBox API client for the simplified UI (endpoints under /api/v2, plus chat and Jira filing).

export type State = 'cause_found' | 'no_cause' | 'failed'

export interface WhatFailed {
  service: string
  symptom: string
  alert: string
  rule: string
  value: number | null
  fired_at: string
}

export interface ListItem {
  run_id: string
  state: State
  title: string
  severity: string
  when: string | null
  saved_at: string
  what_failed: WhatFailed
  cause?: { service: string; explanation: string; confidence: string }
  line: string | null
  live: boolean
  jira: JiraFiled | null
  duration_s: number | null
}

export interface Change {
  service: string
  version: string | null
  deploy: string | null
  build: string | null
  commit: string | null
  commit_title: string | null
  settings_changed: string | null
  lines: { file: string; changes: string[] }[]
  code_check: string[]
}

export interface Detail extends ListItem {
  incident_id: string
  change?: Change | null
  fix?: string[]
  evidence?: { id: string; kind: string; service: string; time: string; text: string }[]
  related_ticket?: string | null
  related_ticket_url?: string | null
  why_no_cause?: string[]
  next_step?: string | null
  failure?: string
  error?: string
}

export interface FiringAlert {
  rule: string
  service: string
  symptom: string
  metric: string
  condition: string
  value: number
  since: string
  firing: boolean
}

export interface JiraFiled {
  key: string
  url: string
  linked: string[]
  filed_at: string
  summary: string
}

export interface JobStatus {
  job_id: string
  status: string
  run_id: string | null
  error: string | null
  steps: string[]
}

export interface Turn {
  role: 'user' | 'assistant'
  text: string
  citations: string[]
  confidence: string | null
  verification: { verdict: string; unsupported_tokens?: string[] } | null
  seconds: number
}

export interface ChatSession {
  session_id: string
  title: string
  turns: Turn[]
}

export interface Health {
  ok: boolean
  model?: string
}

async function readError(res: Response): Promise<string> {
  try {
    const j = await res.json()
    return typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail ?? j)
  } catch {
    return res.statusText
  }
}

async function get<T>(path: string): Promise<T> {
  const res = await fetch(path, { headers: { Accept: 'application/json' } })
  if (!res.ok) throw new Error(await readError(res))
  return (await res.json()) as T
}

async function post<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!res.ok) throw new Error(await readError(res))
  return (await res.json()) as T
}

const enc = encodeURIComponent

export const api = {
  health: () => get<Health>('/api/health'),
  investigations: (all = false) => get<ListItem[]>(`/api/v2/investigations${all ? '?all=true' : ''}`),
  investigation: (runId: string) => get<Detail>(`/api/v2/investigations/${enc(runId)}`),
  alerts: () => get<{ monitoring: boolean; alerts: FiringAlert[] }>('/api/v2/alerts'),
  investigate: (rule: string) => post<{ job_id: string }>('/api/v2/investigate', { rule }),
  job: (jobId: string) => get<JobStatus>(`/api/v2/jobs/${enc(jobId)}`),
  jobs: () => get<{ job_id: string; status: string; request?: { alert?: string } }[]>('/api/jobs'),
  fileToJira: (runId: string) => post<JiraFiled>(`/api/runs/${enc(runId)}/jira`),
  chatStart: (runId: string) => post<ChatSession>('/api/chat/sessions', { mode: 'run', run_id: runId }),
  chatAsk: (sid: string, text: string) =>
    post<{ turn: Turn; session: ChatSession }>(`/api/chat/sessions/${enc(sid)}/messages`, { text }),
  exportUrl: (runId: string) => `/api/runs/${enc(runId)}/export`,
}
