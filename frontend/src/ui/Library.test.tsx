import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import '../i18n'
import type { Job, Song } from '../api'
import { Library } from './Library'
import { callsTo, makeJob, makeSong, stubFetch } from './testUtils'

interface Backend {
  songs: Song[]
  jobs: Job[]
  device: string
}

let backend: Backend

function routes(url: string, init?: RequestInit): unknown {
  const method = init?.method ?? 'GET'
  const path = url.replace(/^\/api/, '')
  if (path === '/songs' && method === 'GET') return backend.songs
  if (path === '/jobs' && method === 'GET') return backend.jobs
  if (path === '/shutdown' && method === 'POST') return { message: 'ok' }
  if (path === '/system') return { version: '0', device: backend.device, model_ready: true, queued_jobs: 0 }
  if (path === '/songs' && method === 'POST') {
    const song = makeSong({ id: 'new', title: 'subida', status: 'pending', duration_seconds: null })
    const job = makeJob({ id: 'jn', song_id: 'new', fraction: 0.1 })
    backend.songs.push(song)
    backend.jobs.push(job)
    return new Response(JSON.stringify({ song, job }), { status: 201 })
  }
  const m = /^\/songs\/([^/]+)(\/retry)?$/.exec(path)
  if (m) {
    const song = backend.songs.find((s) => s.id === m[1])!
    if (m[2]) {
      song.status = 'pending'
      const job = makeJob({ id: 'jr', song_id: song.id, fraction: 0 })
      backend.jobs.push(job)
      return { song, job }
    }
    if (method === 'PATCH') return Object.assign(song, JSON.parse(String(init!.body)))
    if (method === 'DELETE') {
      backend.songs = backend.songs.filter((s) => s.id !== song.id)
      return undefined
    }
  }
  if (method === 'DELETE' && path.startsWith('/jobs/')) {
    const job = backend.jobs.find((j) => path.endsWith(j.id))!
    backend.songs = backend.songs.filter((s) => s.id !== job.song_id)
    backend.jobs = backend.jobs.filter((j) => j !== job)
    return { ...job, status: 'cancelled' }
  }
  throw new Error(`unexpected ${method} ${url}`)
}

let fetchMock: ReturnType<typeof stubFetch>

beforeEach(() => {
  backend = { songs: [], jobs: [], device: 'cpu' }
  fetchMock = stubFetch((url, init) => routes(url, init))
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

test('estado vacío y dispositivo', async () => {
  backend.device = 'cuda'
  render(<Library />)
  expect(await screen.findByText(/Todavía no hay canciones/)).toBeInTheDocument()
  expect(await screen.findByText('Separando con GPU')).toBeInTheDocument()
})

test('indica CPU', async () => {
  render(<Library />)
  expect(await screen.findByText('Separando con CPU')).toBeInTheDocument()
})

test('lista con favoritas primero, BPM y enlace al mezclador', async () => {
  backend.songs = [
    makeSong({ id: 'a', title: 'Antigua', created_at: '2025-01-01T00:00:00+00:00' }),
    makeSong({ id: 'b', title: 'Reciente', bpm: 120.4, created_at: '2026-03-01T00:00:00+00:00' }),
    makeSong({ id: 'c', title: 'Favorita', favorite: true, created_at: '2024-01-01T00:00:00+00:00' }),
  ]
  render(<Library />)
  await screen.findByText('Favorita')
  const titles = screen.getAllByRole('listitem').map((li) => li.querySelector('.song-title')!.textContent)
  expect(titles).toEqual(['Favorita', 'Reciente', 'Antigua'])
  expect(screen.getByText('120 BPM')).toBeInTheDocument()
  expect(screen.getByText('Reciente').closest('a')).toHaveAttribute('href', '#/song/b')
  expect(screen.getAllByText('2:05').length).toBe(3)
})

test('sube un archivo y hace sondeo del progreso hasta terminar', async () => {
  render(<Library />)
  await screen.findByText(/Todavía no hay canciones/)
  const file = new File(['x'], 'tema.mp3', { type: 'audio/mpeg' })
  fireEvent.change(screen.getByTestId('file-input'), { target: { files: [file] } })

  expect(await screen.findByText('subida')).toBeInTheDocument()
  await screen.findByText(/Separando pistas · 10 %/)

  backend.jobs[0] = { ...backend.jobs[0], fraction: 0.55 }
  await waitFor(() => expect(screen.getByText(/Separando pistas · 55 %/)).toBeInTheDocument(), { timeout: 3000 })
  expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '55')

  backend.songs[0].status = 'ready'
  backend.jobs = []
  await waitFor(() => expect(screen.getByText('subida').closest('a')).not.toBeNull(), { timeout: 3000 })
  expect(screen.queryByRole('progressbar')).toBeNull()
})

test('rechaza extensiones no admitidas sin llamar a la API', async () => {
  render(<Library />)
  await screen.findByText(/Todavía no hay canciones/)
  fireEvent.change(screen.getByTestId('file-input'), {
    target: { files: [new File(['x'], 'notas.txt')] },
  })
  expect(await screen.findByRole('alert')).toHaveTextContent('notas.txt')
  expect(callsTo(fetchMock, 'POST', /\/songs$/)).toHaveLength(0)
})

test('admite soltar archivos en la zona', async () => {
  render(<Library />)
  await screen.findByText(/Todavía no hay canciones/)
  const zone = screen.getByText('Arrastra aquí una canción').closest('.dropzone')!
  fireEvent.drop(zone, { dataTransfer: { files: [new File(['x'], 'a.flac')] } })
  await screen.findByText('subida')
  expect(callsTo(fetchMock, 'POST', /\/songs$/)).toHaveLength(1)
})

test('renombra en línea', async () => {
  backend.songs = [makeSong()]
  render(<Library />)
  fireEvent.click(await screen.findByRole('button', { name: 'Renombrar' }))
  const input = screen.getByLabelText('Nuevo título')
  fireEvent.change(input, { target: { value: '  Otro nombre ' } })
  fireEvent.submit(input.closest('form')!)
  expect(await screen.findByText('Otro nombre')).toBeInTheDocument()
  const [call] = callsTo(fetchMock, 'PATCH', /\/songs\/a1$/)
  expect(JSON.parse(String((call[1] as RequestInit).body))).toEqual({ title: 'Otro nombre' })
})

test('Escape cancela el renombrado', async () => {
  backend.songs = [makeSong()]
  render(<Library />)
  fireEvent.click(await screen.findByRole('button', { name: 'Renombrar' }))
  fireEvent.keyDown(screen.getByLabelText('Nuevo título'), { key: 'Escape' })
  expect(screen.queryByLabelText('Nuevo título')).toBeNull()
  expect(callsTo(fetchMock, 'PATCH', /./)).toHaveLength(0)
})

test('marca y desmarca favorita', async () => {
  backend.songs = [makeSong()]
  render(<Library />)
  const star = await screen.findByRole('button', { name: 'Marcar como favorita' })
  expect(star).toHaveAttribute('aria-pressed', 'false')
  fireEvent.click(star)
  const pressed = await screen.findByRole('button', { name: 'Quitar de favoritas' })
  expect(pressed).toHaveAttribute('aria-pressed', 'true')
  const [call] = callsTo(fetchMock, 'PATCH', /\/songs\/a1$/)
  expect(JSON.parse(String((call[1] as RequestInit).body))).toEqual({ favorite: true })
})

test('borra tras confirmar y no borra si se dice que no', async () => {
  backend.songs = [makeSong()]
  render(<Library />)
  fireEvent.click(await screen.findByRole('button', { name: 'Borrar' }))
  expect(screen.getByText(/¿Borrar «Mi canción»/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'No' }))
  expect(callsTo(fetchMock, 'DELETE', /./)).toHaveLength(0)

  fireEvent.click(screen.getByRole('button', { name: 'Borrar' }))
  fireEvent.click(screen.getByRole('button', { name: 'Sí, borrar' }))
  await waitFor(() => expect(screen.queryByText('Mi canción')).toBeNull())
  expect(callsTo(fetchMock, 'DELETE', /\/songs\/a1$/)).toHaveLength(1)
})

test('cancela una separación en curso', async () => {
  backend.songs = [makeSong({ status: 'processing' })]
  backend.jobs = [makeJob()]
  render(<Library />)
  fireEvent.click(await screen.findByRole('button', { name: 'Cancelar separación' }))
  await waitFor(() => expect(screen.queryByText('Mi canción')).toBeNull())
  expect(callsTo(fetchMock, 'DELETE', /\/jobs\/j1$/)).toHaveLength(1)
})

test('muestra el error y reintenta', async () => {
  backend.songs = [makeSong({ status: 'error', error: 'Archivo dañado' })]
  render(<Library />)
  expect(await screen.findByRole('alert')).toHaveTextContent('Error: Archivo dañado')
  fireEvent.click(screen.getByRole('button', { name: 'Reintentar' }))
  await waitFor(() => expect(screen.getByRole('progressbar')).toBeInTheDocument())
  expect(callsTo(fetchMock, 'POST', /\/songs\/a1\/retry$/)).toHaveLength(1)
  expect(within(screen.getByRole('listitem')).queryByText(/Archivo dañado/)).toBeNull()
})

test('muestra el error de carga de la biblioteca', async () => {
  fetchMock.mockImplementation(async () => new Response(JSON.stringify({ detail: 'caído' }), { status: 500 }))
  render(<Library />)
  expect(await screen.findByText(/No se pudo cargar la biblioteca: caído/)).toBeInTheDocument()
})

test('subida demasiado grande (413) muestra un mensaje claro', async () => {
  fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
    if ((init?.method ?? 'GET') === 'POST')
      return new Response(JSON.stringify({ detail: 'Payload Too Large' }), { status: 413 })
    return new Response(JSON.stringify(String(input).endsWith('/system') ? { device: 'cpu' } : []), { status: 200 })
  })
  render(<Library />)
  await screen.findByText(/Todavía no hay canciones/)
  fireEvent.change(screen.getByTestId('file-input'), { target: { files: [new File(['x'], 'enorme.wav')] } })
  expect(await screen.findByRole('alert')).toHaveTextContent('«enorme.wav» es demasiado grande para subirlo.')
})

test('muestra el aviso "Sin conexión con la app" cuando falla el servidor', async () => {
  backend.songs = [makeSong({ status: 'processing' })]
  backend.jobs = [makeJob()]
  render(<Library />)
  await screen.findByText('Mi canción')
  fetchMock.mockImplementation(async () => {
    throw new TypeError('Failed to fetch')
  })
  expect(await screen.findByText('Sin conexión con la app', {}, { timeout: 3000 })).toBeInTheDocument()
  expect(screen.getByText('Mi canción')).toBeInTheDocument()
})

test('cierra la app tras confirmar y avisa de que se puede cerrar la pestaña', async () => {
  vi.stubGlobal('confirm', vi.fn(() => true))
  render(<Library />)
  fireEvent.click(await screen.findByRole('button', { name: 'Cerrar JamSplitter' }))
  expect(await screen.findByText(/Puedes cerrar esta pestaña/)).toBeInTheDocument()
  expect(callsTo(fetchMock, 'POST', /\/shutdown$/)).toHaveLength(1)
})

test('no cierra la app si se cancela la confirmación', async () => {
  vi.stubGlobal('confirm', vi.fn(() => false))
  render(<Library />)
  fireEvent.click(await screen.findByRole('button', { name: 'Cerrar JamSplitter' }))
  expect(callsTo(fetchMock, 'POST', /\/shutdown$/)).toHaveLength(0)
  expect(screen.queryByText(/Puedes cerrar esta pestaña/)).toBeNull()
})
