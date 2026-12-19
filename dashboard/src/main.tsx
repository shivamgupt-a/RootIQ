import { createRoot } from 'react-dom/client'
import './style.css'
import App from './App'

const embedded = document.getElementById('demo-data')
createRoot(document.getElementById('root')!).render(
  <App offline={embedded ? JSON.parse(embedded.textContent!) : undefined} />
)
