import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import { DEMO } from './api'
import App from './App.jsx'
import Report from './Report.jsx'

// Not on the public demo, because everyone can read the tickets there.
const reporting = !DEMO && /^\/report\/?$/.test(window.location.pathname)

createRoot(document.getElementById('root')).render(
  <StrictMode>
    {reporting ? <Report /> : <App />}
  </StrictMode>,
)
