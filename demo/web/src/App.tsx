import { useEffect, useState } from 'react'
import { ShopPage } from './pages/ShopPage'
import { ControlsPage } from './pages/ControlsPage'
import { OrdersPage } from './pages/OrdersPage'

type Route = 'shop' | 'orders' | 'controls'

const routeFromHash = (): Route =>
  window.location.hash === '#/controls' ? 'controls' : window.location.hash === '#/orders' ? 'orders' : 'shop'

export default function App() {
  const [route, setRoute] = useState<Route>(routeFromHash)
  useEffect(() => {
    const on = () => setRoute(routeFromHash())
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])

  return (
    <div className={`app app-${route}`}>
      <header className="topbar">
        <div className="topbar-inner">
          <a className="brand" href="#/">
            <span className="logo" aria-hidden="true">DS</span>
            <span className="brand-text">
              <span className="brand-name">Demo Shop</span>
              <span className="brand-sub">Everyday goods, delivered</span>
            </span>
          </a>
          <nav className="tabs" aria-label="pages">
            <a href="#/" className={route === 'shop' ? 'active' : ''} aria-current={route === 'shop' ? 'page' : undefined}>
              Shop
            </a>
            <a href="#/orders" className={route === 'orders' ? 'active' : ''} aria-current={route === 'orders' ? 'page' : undefined}>
              My orders
            </a>
            <a
              href="#/controls"
              className={`tab-controls ${route === 'controls' ? 'active' : ''}`}
              aria-current={route === 'controls' ? 'page' : undefined}
            >
              Demo controls
            </a>
          </nav>
        </div>
        {route === 'controls' && (
          <div className="operator-strip">
            <div className="topbar-inner">
              <span className="operator-tag">Operator</span>
              Break and repair the shop for a demonstration · BlackBox cannot see this page
            </div>
          </div>
        )}
      </header>
      <main className="content">
        {route === 'shop' ? <ShopPage /> : route === 'orders' ? <OrdersPage /> : <ControlsPage />}
      </main>
    </div>
  )
}
