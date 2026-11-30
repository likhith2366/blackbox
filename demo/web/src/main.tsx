import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { reportProblem } from './lib/api'

// Anything that breaks in the page is reported to the shop API, like a real storefront's error reporting.
window.addEventListener('error', (e) => reportProblem(`page error: ${e.message}`, 'page', undefined, `${e.filename}:${e.lineno}`))
window.addEventListener('unhandledrejection', (e) =>
  reportProblem(`page error: ${e.reason instanceof Error ? e.reason.message : String(e.reason)}`, 'page'),
)

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
