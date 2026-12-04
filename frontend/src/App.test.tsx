import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import App from './App'
import { parseHash } from './ui/route'
import { ErrorBoundary } from './ui/ErrorBoundary'
import { stubFetch } from './ui/testUtils'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  window.location.hash = ''
})

test('la ruta por defecto es la biblioteca', async () => {
  stubFetch((url) => (url.endsWith('/system') ? { device: 'cpu' } : []))
  render(<App />)
  expect(await screen.findByRole('heading', { name: 'Biblioteca' })).toBeInTheDocument()
})

test('parseHash distingue biblioteca y canción', () => {
  expect(parseHash('')).toEqual({ page: 'library' })
  expect(parseHash('#/')).toEqual({ page: 'library' })
  expect(parseHash('#/song/abc123')).toEqual({ page: 'song', id: 'abc123' })
})

test('un hash malformado cae en la biblioteca', async () => {
  expect(parseHash('#/song/%E0%A4%A')).toEqual({ page: 'library' })
  window.location.hash = '#/song/%E0%A4%A'
  stubFetch((url) => (url.endsWith('/system') ? { device: 'cpu' } : []))
  render(<App />)
  expect(await screen.findByRole('heading', { name: 'Biblioteca' })).toBeInTheDocument()
})

test('ErrorBoundary muestra el mensaje y vuelve a la biblioteca', async () => {
  stubFetch((url) => (url.endsWith('/system') ? { device: 'cpu' } : []))
  const spy = vi.spyOn(console, 'error').mockImplementation(() => undefined)
  let broken = true
  function Bomb() {
    if (broken) throw new Error('boom')
    return <p>ok</p>
  }
  render(
    <ErrorBoundary>
      <Bomb />
    </ErrorBoundary>,
  )
  expect(screen.getByRole('alert')).toHaveTextContent('Algo ha fallado')
  broken = false
  window.location.hash = '#/song/x'
  fireEvent.click(screen.getByRole('button', { name: 'Volver a la biblioteca' }))
  expect(window.location.hash).toBe('#/')
  expect(screen.getByText('ok')).toBeInTheDocument()
  spy.mockRestore()
})
