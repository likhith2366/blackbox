import { useCallback, useEffect, useState } from 'react'
import { getOrderHistory, reportProblem } from '../lib/api'
import type { PastOrder } from '../lib/api'
import { money } from '../lib/catalog'
import { isOk } from '../lib/http'
import { Card, Empty, Notice, Spinner } from '../components/ui'
import { customerIdForThisBrowser } from './ShopPage'

const NAMES: Record<string, string> = {
  'sku-1001': 'Canvas tote bag',
  'sku-1002': 'Ceramic mug',
  'sku-2040': 'Desk lamp',
  'sku-3310': 'Wool throw',
  'sku-4420': 'Wireless headphones',
  'sku-5005': 'Espresso grinder',
  'sku-7781': 'Standing desk frame',
}

export function OrdersPage() {
  const [cid] = useState(customerIdForThisBrowser)
  const [orders, setOrders] = useState<PastOrder[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)

  const load = useCallback(async () => {
    setBusy(true)
    setProblem(null)
    const o = await getOrderHistory(cid)
    const list = (o.bodyJson as { orders?: PastOrder[] } | undefined)?.orders
    if (isOk(o) && Array.isArray(list)) setOrders(list)
    else {
      const why = !isOk(o)
        ? `load order history failed (HTTP ${o.status ?? 'no response'})`
        : 'order history could not be shown: response has no orders list'
      reportProblem(why, 'load order history', cid, o.bodyText)
      setProblem('We could not load your orders. Please try again.')
    }
    setBusy(false)
  }, [cid])

  useEffect(() => {
    void load()
  }, [load])

  return (
    <div style={{ maxWidth: 760, margin: '0 auto' }}>
      <Card
        title="My orders"
        aside={
          <button className="link" onClick={() => void load()} disabled={busy}>
            Refresh
          </button>
        }
      >
        {problem && (
          <Notice tone="warn" title="Something went wrong">
            {problem}
          </Notice>
        )}
        {!orders ? (
          busy ? <Spinner label="Loading your orders…" /> : <Empty>Orders not available.</Empty>
        ) : orders.length === 0 ? (
          <Empty>You have not placed any orders yet.</Empty>
        ) : (
          <ul style={{ listStyle: 'none', padding: 0, margin: 0 }}>
            {orders.map((o) => (
              <li key={o.order_id} className="order-line">
                <span className="what">
                  {NAMES[o.item] ?? o.item} × {o.qty}
                </span>
                <span className="muted">{new Date(o.placed_at).toLocaleString()}</span>
                <span style={{ flex: 1 }} />
                <span className="mono">{money(o.amount)}</span>
              </li>
            ))}
          </ul>
        )}
        <p className="hint">Customer #{cid}</p>
      </Card>
    </div>
  )
}
