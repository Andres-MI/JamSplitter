import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import App from './App'
import { parseHash } from './ui/route'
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
