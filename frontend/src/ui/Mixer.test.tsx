import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import '../i18n'
import type { AudioEngine } from '../audio'
import { Mixer } from './Mixer'
import { makeSong, stubFetch } from './testUtils'

type Listener = (payload: never) => void

function fakeEngine() {
  const listeners: Record<string, Listener[]> = {}
  let state = 'stopped'
  const engine = {
    duration: 125,
    position: 0,
    on: vi.fn((event: string, fn: Listener) => {
      ;(listeners[event] ??= []).push(fn)
      return () => undefined
    }),
    emit: (event: string, payload: unknown) => listeners[event]?.forEach((fn) => fn(payload as never)),
    load: vi.fn(async (sources: { name: string; url: string }[]) => {
      engine.emit('loadprogress', 0.5)
      engine.emit('loaded', { duration: 125, tracks: sources.map((s) => s.name) })
    }),
    toggle: vi.fn(async () => {
      state = state === 'playing' ? 'paused' : 'playing'
      engine.emit('state', state)
    }),
    seek: vi.fn(),
    setMuted: vi.fn(),
    setSoloed: vi.fn(),
    setVolume: vi.fn(),
    dispose: vi.fn(async () => undefined),
  }
  return engine
}

let engine: ReturnType<typeof fakeEngine>

beforeEach(() => {
  engine = fakeEngine()
  stubFetch((url) => {
    if (url.endsWith('/peaks'))
      return { version: 1, rate: 100, duration_seconds: 125, stems: { bass: [-0.5, 0.5, -0.2, 0.2] } }
    return makeSong({ title: 'Tema de prueba' })
  })
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const renderMixer = () =>
  render(<Mixer songId="a1" createEngine={() => engine as unknown as AudioEngine} />)

test('carga las pistas en orden y muestra título y duración', async () => {
  renderMixer()
  expect(await screen.findByRole('heading', { name: 'Tema de prueba' })).toBeInTheDocument()
  await screen.findByTestId('total-time')
  const names = Array.from(document.querySelectorAll('.track-name')).map((n) => n.textContent)
  expect(names).toEqual(['Bajo', 'Guitarra', 'Batería', 'Voz', 'Piano', 'Otros'])
  expect(engine.load.mock.calls[0][0].map((s: { name: string; url: string }) => s.name)).toEqual([
    'bass', 'guitar', 'drums', 'vocals', 'piano', 'other',
  ])
  expect(engine.load.mock.calls[0][0][0].url).toBe('/api/songs/a1/stems/bass')
  expect(screen.getByTestId('total-time')).toHaveTextContent('2:05')
})

test('mute y solo llaman al motor y cambian aria-pressed', async () => {
  renderMixer()
  const mute = await screen.findByRole('button', { name: 'Silenciar Bajo' })
  expect(mute).toHaveAttribute('aria-pressed', 'false')
  fireEvent.click(mute)
  expect(engine.setMuted).toHaveBeenCalledWith('bass', true)
  expect(mute).toHaveAttribute('aria-pressed', 'true')
  fireEvent.click(mute)
  expect(engine.setMuted).toHaveBeenLastCalledWith('bass', false)

  const solo = screen.getByRole('button', { name: 'Solo Voz' })
  fireEvent.click(solo)
  expect(engine.setSoloed).toHaveBeenCalledWith('vocals', true)
  expect(solo).toHaveAttribute('aria-pressed', 'true')
  // Las demás pistas quedan atenuadas; la que suena no.
  expect(document.querySelector('[data-track="bass"]')).toHaveClass('silent')
  expect(document.querySelector('[data-track="vocals"]')).not.toHaveClass('silent')
})

test('volumen llama al motor', async () => {
  renderMixer()
  const slider = await screen.findByLabelText('Volumen de Batería')
  fireEvent.change(slider, { target: { value: '0.4' } })
  expect(engine.setVolume).toHaveBeenCalledWith('drums', 0.4)
  // Solo cambia el porcentaje visible de esa pista.
  expect(slider.closest('li')).toHaveTextContent('40 %')
  expect(screen.getByLabelText('Volumen de Bajo').closest('li')).toHaveTextContent('100 %')
})

test('play/pausa con el botón y con la barra espaciadora', async () => {
  renderMixer()
  const play = await screen.findByRole('button', { name: 'Reproducir' })
  fireEvent.click(play)
  expect(engine.toggle).toHaveBeenCalledTimes(1)
  expect(await screen.findByRole('button', { name: 'Pausar' })).toBeInTheDocument()

  fireEvent.keyDown(window, { code: 'Space' })
  expect(engine.toggle).toHaveBeenCalledTimes(2)
  await screen.findByRole('button', { name: 'Reproducir' })
})

test('clic en una forma de onda salta a esa posición', async () => {
  renderMixer()
  const wave = await screen.findByLabelText(/Forma de onda de Bajo/)
  wave.getBoundingClientRect = () => ({ left: 100, width: 200, top: 0, right: 300, bottom: 64, height: 64, x: 100, y: 0, toJSON: () => ({}) })
  fireEvent.pointerDown(wave, { clientX: 200 })
  expect(engine.seek).toHaveBeenCalledWith(62.5)
})

test('el tiempo mostrado sigue la posición del motor', async () => {
  vi.useFakeTimers({ toFake: ['requestAnimationFrame', 'cancelAnimationFrame'] })
  try {
    renderMixer()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50)
    })
    engine.position = 65.2
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100)
    })
    expect(screen.getByTestId('current-time')).toHaveTextContent('1:05')
  } finally {
    vi.useRealTimers()
  }
})

test('dispose al desmontar', async () => {
  const { unmount } = renderMixer()
  await screen.findByTestId('total-time')
  unmount()
  expect(engine.dispose).toHaveBeenCalledTimes(1)
})

test('muestra el error de carga', async () => {
  engine.load.mockRejectedValueOnce(new Error('HTTP 404'))
  renderMixer()
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('HTTP 404'))
})

test('el deslizador sigue la reproducción tras usarlo y solo hace seek al soltar', async () => {
  vi.useFakeTimers({ toFake: ['requestAnimationFrame', 'cancelAnimationFrame'] })
  try {
    renderMixer()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50)
    })
    const slider = screen.getByLabelText('Posición de reproducción') as HTMLInputElement
    slider.focus()
    fireEvent.pointerDown(slider)
    fireEvent.change(slider, { target: { value: '30' } })
    fireEvent.change(slider, { target: { value: '40' } })
    expect(engine.seek).not.toHaveBeenCalled()
    expect(screen.getByTestId('current-time')).toHaveTextContent('0:40')
    // Mientras se arrastra, la reproducción no pisa el valor.
    engine.position = 10
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100)
    })
    expect(slider.value).toBe('40')
    fireEvent.pointerUp(window)
    expect(engine.seek).toHaveBeenCalledTimes(1)
    expect(engine.seek).toHaveBeenCalledWith(40)
    // Sigue con el foco, pero vuelve a seguir la reproducción.
    expect(document.activeElement).toBe(slider)
    engine.position = 70
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100)
    })
    expect(slider.value).toBe('70')
  } finally {
    vi.useRealTimers()
  }
})

test('teclado en el deslizador: seek al soltar la tecla', async () => {
  renderMixer()
  const slider = (await screen.findByLabelText('Posición de reproducción')) as HTMLInputElement
  fireEvent.keyDown(slider, { key: 'ArrowRight' })
  fireEvent.change(slider, { target: { value: '5' } })
  expect(engine.seek).not.toHaveBeenCalled()
  fireEvent.keyUp(slider, { key: 'ArrowRight' })
  expect(engine.seek).toHaveBeenCalledWith(5)
})

test('Espacio sobre un botón M/S no alterna la reproducción', async () => {
  renderMixer()
  const mute = await screen.findByRole('button', { name: 'Silenciar Bajo' })
  const down = new KeyboardEvent('keydown', { code: 'Space', bubbles: true, cancelable: true })
  mute.dispatchEvent(down)
  expect(down.defaultPrevented).toBe(false)
  expect(engine.toggle).not.toHaveBeenCalled()
  // En el cuerpo de la página sí.
  fireEvent.keyDown(document.body, { code: 'Space' })
  expect(engine.toggle).toHaveBeenCalledTimes(1)
})

test('muestra el error si toggle se rechaza', async () => {
  engine.toggle.mockRejectedValueOnce(new Error('NotAllowedError'))
  renderMixer()
  fireEvent.click(await screen.findByRole('button', { name: 'Reproducir' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo reproducir el audio: NotAllowedError')
})
