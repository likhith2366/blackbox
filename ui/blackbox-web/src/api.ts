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
  ended?: string | null
  firing: boolean
  investigation?: { job_id: string; status: string; run_id: string | null } | null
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
  incident?: { incident_id: string; alert: { title: string; service: string } }
  source?: { mode: string; run_id?: string | null; incident_id?: string | null } | null
}

export interface ChatSummary {
  session_id: string
  title: string
  mode: string
  incident_id: string
  turns: number
  open: boolean
  run_id: string | null
  can_continue: boolean
  updated: number
}

export interface Rule {
  rule: string
  service: string
  symptom: string
  description: string
}

export interface SnapshotIncident {
  incident_id: string
  alert: { title: string; service: string; condition: string; fired_at: string }
}

export interface SourceStatus {
  source: string
  status: string
  detail: string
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
  alerts: () => get<{ monitoring: boolean; alerts: FiringAlert[]; checked_at?: string; check_every_s?: number }>('/api/v2/alerts'),
  investigate: (rule: string, again = false) =>
    post<{ job_id: string; run_id?: string | null; existing?: boolean }>('/api/v2/investigate', { rule, again }),
  job: (jobId: string) => get<JobStatus>(`/api/v2/jobs/${enc(jobId)}`),
  jobs: () => get<{ job_id: string; status: string; request?: { alert?: string } }[]>('/api/jobs'),
  fileToJira: (runId: string) => post<JiraFiled>(`/api/runs/${enc(runId)}/jira`),
  chatStart: (runId: string) => post<ChatSession>('/api/chat/sessions', { mode: 'run', run_id: runId }),
  chatStartSnapshot: (incidentId: string) =>
    post<ChatSession>('/api/chat/sessions', { mode: 'snapshot', incident_id: incidentId }),
  chatList: () => get<ChatSummary[]>('/api/chat/sessions'),
  chatGet: (sid: string) => get<ChatSession>(`/api/chat/sessions/${enc(sid)}`),
  rules: () => get<Rule[]>('/api/v2/rules'),
  snapshotIncidents: () => get<SnapshotIncident[]>('/api/incidents'),
  investigateSnapshot: (incidentId: string, standard: boolean) =>
    post<{ job_id: string }>('/api/investigations', {
      incident_id: incidentId,
      mode: 'snapshot',
      settings: standard ? 'standard' : 'improved',
    }),
  sources: () => get<{ checked_at: string; sources: SourceStatus[] }>('/api/live/sources'),
  chatAsk: (sid: string, text: string) =>
    post<{ turn: Turn; session: ChatSession }>(`/api/chat/sessions/${enc(sid)}/messages`, { text }),
  exportUrl: (runId: string) => `/api/runs/${enc(runId)}/export`,
}
