import { useEffect, useState } from 'react'
import './i18n'
import { Library } from './ui/Library'
import { Mixer } from './ui/Mixer'
import { parseHash, type Route } from './ui/route'
import './ui/app.css'

function App() {
  const [route, setRoute] = useState<Route>(() => parseHash(window.location.hash))

  useEffect(() => {
    const onHash = () => setRoute(parseHash(window.location.hash))
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  return (
    <main className="app">
      {route.page === 'song' ? <Mixer key={route.id} songId={route.id} /> : <Library />}
    </main>
  )
}

export default App
