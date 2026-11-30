import { useEffect, useState } from 'react'
import {
  CHECKOUT_BASE,
  PAYMENT_BASE,
  controlFaults,
  controlHealth,
  controlInject,
  controlReset,
  controlState,
  isScenarioCapture,
} from '../lib/api'
import type { ControlHealth, ControlState, FaultInfo, LockHolder } from '../lib/api'
import { errorText, isOk, type HttpOutcome } from '../lib/http'
import { usePoll } from '../lib/usePoll'
import { StatusBadge } from '../components/HttpResult'
import { Card, Empty, Notice, Spinner } from '../components/ui'
import { DemoIncidentCard, TrafficCard } from './DemoFlowCards'

const SERVICES: { name: string; base: string; port: number }[] = [
  { name: 'checkout-svc', base: CHECKOUT_BASE, port: 18101 },
  { name: 'payment-svc', base: PAYMENT_BASE, port: 18102 },
]

function ControlApiDown({ o }: { o: HttpOutcome }) {
  return (
    <Notice tone="bad" title="Demo control API not reachable">
      {errorText(o) ?? `HTTP ${o.status}`}. Start it from the repo root with <code>python -m demo.control_api</code>{' '}
      (http://127.0.0.1:8710).
    </Notice>
  )
}

function LockBanner({ lock }: { lock: LockHolder | null }) {
  if (!lock) return null
  return (
    <Notice tone="warn" title={isScenarioCapture(lock) ? 'Scenario capture running' : 'Demo lock held'}>
      {lock.owner} (pid {lock.pid}) since {lock.started}. Inject and reset are refused until it is released.
    </Notice>
  )
}

interface ActionRecord {
  id: number
  label: string
  outcome?: HttpOutcome
}

function Elapsed({ since }: { since: number }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 500)
    return () => clearInterval(t)
  }, [])
  return <span className="mono">{((now - since) / 1000).toFixed(0)} s</span>
}

const FRIENDLY: Record<string, string> = {
  'retry-policy': 'Aggressive retries in checkout',
  'pool-fastpath': 'Connection leak in payments',
  'index-migration': 'Drop a database index',
  'endpoint-port': 'Wrong payment address in checkout',
  'payment-stop': 'Stop the payment service',
  'pool-override': 'Shrink the payment database pool',
  'cart-edit-crash': 'Changing cart quantity breaks',
  'cart-remove-noop': 'Remove from cart does nothing',
  'cart-response-shape': 'Cart page / Refresh shows nothing',
  'h-payment-currency-log': 'Harmless log change (no fault)',
  'h-checkout-qty-limit': 'Harmless quantity limit (no fault)',
  'h-checkout-item-log': 'Harmless log change (no fault)',
  'ops-analyze': 'Routine database maintenance (no fault)',
}

export function ControlsPage() {
  const health = usePoll(controlHealth, 5000)
  const state = usePoll(controlState, 5000)
  const faults = usePoll(controlFaults, 60000)
  const [selected, setSelected] = useState<string>('')
  const [busy, setBusy] = useState<{ label: string; since: number } | null>(null)
  const [actions, setActions] = useState<ActionRecord[]>([])

  const hb = health.outcome && isOk(health.outcome) ? (health.outcome.bodyJson as ControlHealth) : null
  const lock = hb?.lock ?? null
  const faultList = faults.outcome && isOk(faults.outcome) ? (faults.outcome.bodyJson as FaultInfo[]) : null
  const st = state.outcome && isOk(state.outcome) ? (state.outcome.bodyJson as ControlState) : null
  const apiDown = health.outcome && !isOk(health.outcome) ? health.outcome : null

  async function run(label: string, call: () => Promise<HttpOutcome>) {
    if (!window.confirm(`${label}?

This changes the running demo shop.`)) return
    const id = Date.now()
    setBusy({ label, since: id })
    setActions((xs) => [{ id, label }, ...xs])
    const outcome = await call()
    setActions((xs) => xs.map((x) => (x.id === id ? { ...x, outcome } : x)))
    setBusy(null)
    void health.refresh()
    void state.refresh()
  }

  const disabled = !!busy || !!apiDown
  const applied = st?.applied_since_reset ?? []

  return (
    <div className="controls">
      {apiDown && <ControlApiDown o={apiDown} />}
      {hb && <LockBanner lock={lock} />}

      <Card title="Shop status">
        <div className="actions" style={{ gap: 18 }}>
          {SERVICES.map((s) => {
            const v = hb?.services?.[s.name]
            return (
              <span key={s.name} className="store-status" style={{ fontSize: 14 }}>
                <span className="d" style={{ background: !health.outcome ? '#d0d5dd' : v ? '#12b76a' : '#f04438' }} />
                {s.name} {v ? `v${v.version}` : !health.outcome ? '' : 'down'}
              </span>
            )
          })}
          <span style={{ flex: 1 }} />
          <span className="muted small">
            {applied.length === 0
              ? 'Healthy: nothing broken'
              : `Broken now: ${applied.map((a) => FRIENDLY[a.fault_id] ?? a.fault_id).join(', ')}`}
          </span>
        </div>
      </Card>

      <Card title="Break something">
        {!faults.outcome ? (
          <Spinner label="loading" />
        ) : !faultList ? (
          <Empty>Unavailable ({errorText(faults.outcome) ?? `HTTP ${faults.outcome.status}`}).</Empty>
        ) : (
          <fieldset className="faults" disabled={disabled}>
            <legend className="sr-only">Faults</legend>
            {faultList.map((f) => (
              <label key={f.fault_id} className={`fault ${selected === f.fault_id ? 'fault-selected' : ''}`}>
                <input
                  type="radio"
                  name="fault"
                  value={f.fault_id}
                  checked={selected === f.fault_id}
                  onChange={() => setSelected(f.fault_id)}
                />
                <span>
                  <span className="strong">{FRIENDLY[f.fault_id] ?? f.fault_id}</span>
                  <span className="fault-desc">{f.description}</span>
                </span>
              </label>
            ))}
          </fieldset>
        )}
        <div className="actions">
          <button
            className="btn btn-danger"
            data-testid="inject"
            disabled={disabled || !selected}
            onClick={() => void run(`Break: ${FRIENDLY[selected] ?? selected}`, () => controlInject(selected))}
          >
            Break it
          </button>
          <button className="btn" data-testid="reset" disabled={disabled} onClick={() => void run('Repair everything (reset to healthy)', controlReset)}>
            Repair everything
          </button>
          {busy && (
            <span className="busy">
              <Spinner label={busy.label} /> <Elapsed since={busy.since} />
            </span>
          )}
        </div>
        {actions.length > 0 && (
          <ul className="attempts" style={{ marginTop: 14 }}>
            {actions.slice(0, 5).map((a) => (
              <li key={a.id} className="attempt">
                <div className="attempt-head">
                  <span className="strong">{a.label}</span>
                  <span className="muted small">{new Date(a.id).toLocaleTimeString()}</span>
                  {a.outcome ? <StatusBadge o={a.outcome} /> : <Spinner label="waiting for control API" />}
                </div>
                {a.outcome?.status === 409 && (
                  <Notice tone="warn" title="Refused">
                    {errorText(a.outcome)}
                  </Notice>
                )}
              </li>
            ))}
          </ul>
        )}
      </Card>

      <TrafficCard lock={lock} disabled={!!apiDown} />

      <details style={{ marginTop: 16 }}>
        <summary className="muted small" style={{ cursor: 'pointer' }}>Advanced: evaluation snapshots</summary>
        <div style={{ marginTop: 12 }}>
          <DemoIncidentCard disabled={!!busy || !!apiDown} />
        </div>
      </details>
    </div>
  )
}
