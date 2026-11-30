import { useCallback, useEffect, useState } from 'react'
import {
  CHECKOUT_BASE,
  controlHealth,
  getCart,
  getProducts,
  isScenarioCapture,
  postOrder,
  removeFromCart,
  reportProblem,
  serviceHealth,
  setCartQty,
} from '../lib/api'
import type { Cart, ControlHealth, OrderRequest, Product } from '../lib/api'
import { MAX_QTY, money } from '../lib/catalog'
import { fmtMs, isOk, type HttpOutcome } from '../lib/http'
import { usePoll } from '../lib/usePoll'
import { RawBody, StatusBadge } from '../components/HttpResult'
import { Card, Empty, Notice, Spinner } from '../components/ui'

interface Attempt {
  order: OrderRequest
  name: string
  outcome?: HttpOutcome // undefined while in flight
}

function newOrderId(): string {
  const rnd = Math.floor(Math.random() * 36 ** 4).toString(36).padStart(4, '0')
  return `web-${Date.now().toString(36)}-${rnd}`
}

function QtyStepper(props: { value: number; onChange: (n: number) => void; label: string }) {
  const { value, onChange, label } = props
  return (
    <div className="stepper" role="group" aria-label={label}>
      <button onClick={() => onChange(Math.max(0, value - 1))} disabled={value <= 0} aria-label="decrease">
        -
      </button>
      <span className="mono" aria-live="polite">
        {value}
      </span>
      <button onClick={() => onChange(Math.min(MAX_QTY, value + 1))} disabled={value >= MAX_QTY} aria-label="increase">
        +
      </button>
    </div>
  )
}

function ProductCard({ p, qty, setQty }: { p: Product; qty: number; setQty: (n: number) => void }) {
  return (
    <article className="product">
      <div className="product-thumb" aria-hidden="true">
        {p.name
          .split(' ')
          .slice(0, 2)
          .map((w) => w[0].toUpperCase())
          .join('')}
      </div>
      <h3>{p.name}</h3>
      <div className="product-price">{money(p.price)}</div>
      {qty === 0 ? (
        <button className="btn" onClick={() => setQty(1)}>
          Add to cart
        </button>
      ) : (
        <QtyStepper value={qty} onChange={setQty} label={`quantity of ${p.sku}`} />
      )}
    </article>
  )
}

function CheckoutHealth() {
  const { outcome } = usePoll(() => serviceHealth(CHECKOUT_BASE), 10000)
  const body = outcome?.bodyJson as { status?: string; version?: string } | undefined
  const up = !!outcome && isOk(outcome) && body?.status === 'ok'
  return (
    <span className="store-status" title={up ? `checkout-svc v${body?.version}` : undefined}>
      <span className="d" style={{ background: !outcome ? '#d0d5dd' : up ? '#12b76a' : '#f04438' }} />
      {!outcome ? 'Checking store' : up ? 'Store online' : 'Store unavailable'}
    </span>
  )
}

function friendly(o: HttpOutcome): string {
  if (isOk(o)) return 'Order placed — payment approved'
  if (o.kind === 'client-timeout') return 'The store took too long to answer — please try again'
  if (o.kind !== 'response') return 'The store is not reachable right now'
  const body = o.bodyJson as { error?: string } | undefined
  if (o.status !== undefined && o.status >= 500) return `Something went wrong on our side${body?.error ? ` (${body.error})` : ''} — please try again`
  return `Order not accepted${body?.error ? `: ${body.error}` : ''}`
}

function AttemptRow({ a }: { a: Attempt }) {
  const o = a.outcome
  const [open, setOpen] = useState(false)
  const name = a.name
  return (
    <li className="order-line" style={{ flexWrap: 'wrap' }}>
      <span className="what">
        {name} × {a.order.qty}
      </span>
      <span className="muted">{money(a.order.amount)}</span>
      <span style={{ flex: 1 }} />
      {o ? (
        <span className={isOk(o) ? 'status-ok' : 'status-bad'}>{friendly(o)}</span>
      ) : (
        <Spinner label="Placing order…" />
      )}
      {o && (
        <button className="link" onClick={() => setOpen(!open)}>
          {open ? 'hide details' : 'details'}
        </button>
      )}
      {open && o && (
        <div className="order-details" style={{ width: '100%' }}>
          <div className="mono">
            {a.order.order_id} · <StatusBadge o={o} /> · {fmtMs(o.durationMs)}
          </div>
          <RawBody o={o} />
        </div>
      )}
    </li>
  )
}

export function customerIdForThisBrowser(): number {
  try {
    const saved = Number(localStorage.getItem('shop.customer'))
    if (Number.isInteger(saved) && saved > 0) return saved
    const id = 1 + Math.floor(Math.random() * 20000)
    localStorage.setItem('shop.customer', String(id))
    return id
  } catch {
    return 1 + Math.floor(Math.random() * 20000)
  }
}

/** The same check the shop client in demo/loadgen.py makes before showing a cart. */
function cartFrom(o: HttpOutcome): Cart | null {
  const b = o.bodyJson as Partial<Cart> | undefined
  return b && Array.isArray(b.items) ? (b as Cart) : null
}

export function ShopPage() {
  const [cid] = useState(customerIdForThisBrowser)
  const [products, setProducts] = useState<Product[] | null>(null)
  const [cart, setCart] = useState<Cart | null>(null)
  const [cartBusy, setCartBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [note, setNote] = useState('')
  const [attempts, setAttempts] = useState<Attempt[]>([])
  const [submitting, setSubmitting] = useState(false)
  const lockPoll = usePoll(controlHealth, 10000)

  const lock =
    lockPoll.outcome && isOk(lockPoll.outcome) ? (lockPoll.outcome.bodyJson as ControlHealth).lock : null
  const captureRunning = isScenarioCapture(lock)

  /** Report what went wrong to the shop team and tell the customer in plain words. */
  const fail = useCallback(
    (message: string, action: string, shown: string, detail?: string) => {
      reportProblem(message, action, cid, detail)
      setProblem(shown)
    },
    [cid],
  )

  // one cart call: returns the new cart, or null after reporting the problem
  const cartCall = useCallback(
    async (action: string, call: () => Promise<HttpOutcome>, shown: string): Promise<Cart | null> => {
      const o = await call()
      if (!isOk(o)) {
        fail(o.status ? `${action} failed (HTTP ${o.status})` : `${action} failed: no response`, action, shown, o.bodyText)
        return null
      }
      const c = cartFrom(o)
      if (!c) {
        fail('cart could not be shown: response has no items list', action, shown, o.bodyText)
        return null
      }
      return c
    },
    [fail],
  )

  const refresh = useCallback(async () => {
    setCartBusy(true)
    setProblem(null)
    const c = await cartCall('refresh cart', () => getCart(cid), 'We could not load your cart. Please try again.')
    if (c) setCart(c)
    setCartBusy(false)
  }, [cartCall, cid])

  const [search, setSearch] = useState('')
  useEffect(() => {
    const q = search.trim()
    const action = q ? 'search products' : 'load products'
    const t = window.setTimeout(async () => {
      const o = await getProducts(q)
      const list = (o.bodyJson as { products?: Product[] } | undefined)?.products
      if (isOk(o) && Array.isArray(list)) setProducts(list)
      else {
        setProducts([])
        fail(`${action} failed (HTTP ${o.status ?? 'no response'})`, action, 'We could not load the products.')
      }
    }, q ? 300 : 0)
    return () => window.clearTimeout(t)
  }, [search, fail])

  useEffect(() => {
    void refresh()
  }, [refresh])

  const qtyOf = (c: Cart | null, sku: string) => c?.items.find((i) => i.sku === sku)?.qty ?? 0

  async function setQty(sku: string, n: number) {
    const before = qtyOf(cart, sku)
    const action = n === 0 ? 'remove from cart' : before === 0 ? 'add to cart' : 'change quantity'
    const shown =
      action === 'remove from cart'
        ? 'We could not remove that item. Please try again.'
        : action === 'add to cart'
          ? 'We could not add that item. Please try again.'
          : 'We could not change the quantity. Please try again.'
    setCartBusy(true)
    setProblem(null)
    const c = await cartCall(action, () => (n === 0 ? removeFromCart(cid, sku) : setCartQty(cid, sku, n)), shown)
    if (c) {
      setCart(c)
      if (action === 'remove from cart' && qtyOf(c, sku) > 0)
        fail('remove from cart did nothing: item still in cart', action, 'That item is still in your cart. Please try again.')
      else if (action === 'change quantity' && qtyOf(c, sku) !== n)
        fail('change quantity did nothing: quantity not updated', action, 'The quantity did not change. Please try again.')
    }
    setCartBusy(false)
  }

  async function checkout() {
    if (!cart) return
    setSubmitting(true)
    // checkout-svc accepts one item per order, so each cart line is its own POST /orders.
    for (const l of cart.items) {
      const order: OrderRequest = {
        order_id: newOrderId(),
        customer_id: cid,
        item: l.sku,
        qty: l.qty,
        amount: l.line_total,
        currency: 'USD',
        ...(note.trim() ? { note: note.trim() } : {}),
      }
      setAttempts((xs) => [{ order, name: l.name }, ...xs])
      const outcome = await postOrder(order)
      setAttempts((xs) => xs.map((x) => (x.order.order_id === order.order_id ? { ...x, outcome } : x)))
      if (isOk(outcome)) {
        const c = await cartCall(
          'remove from cart',
          () => removeFromCart(cid, l.sku),
          'Your order was placed, but the cart did not update.',
        )
        if (c) setCart(c)
      }
    }
    setSubmitting(false)
  }

  const lines = cart?.items ?? []
  return (
    <div className="shop-grid">
      <div className="shop-main">
        <Card
          title="Products"
          aside={
            <input
              className="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search products"
              aria-label="search products"
            />
          }
        >
          {products && products.length === 0 && search.trim() && <Empty>No products match "{search.trim()}".</Empty>}
          {!products ? (
            <Spinner label="Loading products…" />
          ) : (
            <div className="products">
              {products.map((p) => (
                <ProductCard key={p.sku} p={p} qty={qtyOf(cart, p.sku)} setQty={(n) => void setQty(p.sku, n)} />
              ))}
            </div>
          )}
        </Card>

        <Card
          title="Your orders"
          aside={
            attempts.length > 0 && (
              <button className="link" onClick={() => setAttempts([])} disabled={submitting}>
                Clear
              </button>
            )
          }
        >
          {attempts.length === 0 ? (
            <Empty>No orders yet.</Empty>
          ) : (
            <ul className="attempts" style={{ listStyle: 'none', padding: 0, margin: 0 }}>
              {attempts.map((a) => (
                <AttemptRow key={a.order.order_id} a={a} />
              ))}
            </ul>
          )}
        </Card>
      </div>

      <aside className="shop-side">
        <Card
          title="Cart"
          aside={
            <span style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
              <CheckoutHealth />
              <button className="link" onClick={() => void refresh()} disabled={cartBusy}>
                Refresh
              </button>
            </span>
          }
        >
          {problem && (
            <Notice tone="warn" title="Something went wrong">
              {problem}
            </Notice>
          )}
          {!cart ? (
            cartBusy ? <Spinner label="Loading cart…" /> : <Empty>Cart not available.</Empty>
          ) : lines.length === 0 ? (
            <Empty>Your cart is empty.</Empty>
          ) : (
            <ul className="cart-lines">
              {lines.map((l) => (
                <li key={l.sku}>
                  <div>
                    {l.name}{' '}
                    <button
                      className="link"
                      onClick={() => void setQty(l.sku, 0)}
                      disabled={cartBusy}
                      aria-label={`remove ${l.name}`}
                    >
                      Remove
                    </button>
                  </div>
                  <QtyStepper value={l.qty} onChange={(n) => void setQty(l.sku, n)} label={`quantity of ${l.sku}`} />
                  <div className="mono right">{money(l.line_total)}</div>
                </li>
              ))}
              <li className="cart-total">
                <span>Total</span>
                <span className="mono">{money(cart.total)}</span>
              </li>
            </ul>
          )}

          <label className="field">
            <span>Delivery note (optional)</span>
            <input value={note} maxLength={400} onChange={(e) => setNote(e.target.value)} placeholder="e.g. call on arrival" />
          </label>

          {captureRunning && lock && (
            <Notice tone="warn" title="Demo environment busy">
              A scenario capture is running ({lock.owner}, since {lock.started}). Orders are disabled so they do not
              land in the capture.
            </Notice>
          )}

          <button
            className="btn btn-primary btn-block"
            disabled={lines.length === 0 || submitting || cartBusy || captureRunning}
            onClick={() => void checkout()}
          >
            {submitting ? (
              <Spinner label="Placing order…" />
            ) : (
              `Place order${lines.length > 1 ? 's' : ''} · ${money(cart?.total ?? 0)}`
            )}
          </button>
          <p className="hint">Signed in as customer #{cid}</p>
        </Card>
      </aside>
    </div>
  )
}
