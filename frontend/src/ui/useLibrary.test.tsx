import { act, cleanup, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Job, Song } from '../api'
import { makeJob, makeSong } from './testUtils'
import { useLibrary } from './useLibrary'

type Deferred<T> = { promise: Promise<T>; resolve: (v: T) => void; reject: (e: unknown) => void }
const defer = <T,>(): Deferred<T> => {
  const d = {} as Deferred<T>
  d.promise = new Promise<T>((res, rej) => {
    d.resolve = res
    d.reject = rej
  })
  return d
}

let songs: Song[]
let jobs: Job[]
let listCalls: number
let fail: boolean
let gate: Deferred<void> | null

beforeEach(() => {
  vi.useFakeTimers()
  songs = []
  jobs = []
  listCalls = 0
  fail = false
  gate = null
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith('/songs')) {
        listCalls++
        const snapshot = JSON.parse(JSON.stringify(songs))
        if (gate) await gate.promise
        if (fail) throw new TypeError('Failed to fetch')
        return new Response(JSON.stringify(snapshot), { status: 200 })
      }
      if (url.endsWith('/jobs')) return new Response(JSON.stringify(jobs), { status: 200 })
      return new Response(JSON.stringify({ device: 'cpu' }), { status: 200 })
    }),
  )
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const tick = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)))

test('el sondeo no se solapa: espera a que termine la petición anterior', async () => {
  songs = [makeSong({ status: 'processing' })]
  jobs = [makeJob()]
  renderHook(() => useLibrary())
  await tick(0)
  expect(listCalls).toBe(1)
  gate = defer<void>()
  await tick(500)
  expect(listCalls).toBe(2)
  await tick(5000) // petición lenta en curso: no se lanzan más
  expect(listCalls).toBe(2)
  gate.resolve()
  gate = null
  await tick(0)
  await tick(500)
  expect(listCalls).toBe(3)
})

test('una respuesta lenta no resucita una canción borrada', async () => {
  songs = [makeSong({ status: 'processing' })]
  jobs = [makeJob()]
  const { result } = renderHook(() => useLibrary())
  await tick(0)
  expect(result.current.songs).toHaveLength(1)
  gate = defer<void>()
  await tick(500) // sondeo en vuelo con el snapshot que aún contiene la canción
  act(() => result.current.remove('a1'))
  songs = []
  jobs = []
  gate.resolve()
  gate = null
  await tick(0)
  expect(result.current.songs).toHaveLength(0)
  await tick(2000)
  expect(result.current.songs).toHaveLength(0)
})

test('con el servidor caído avisa y espacia los sondeos hasta ~10 s; se recupera', async () => {
  songs = [makeSong({ status: 'processing' })]
  jobs = [makeJob()]
  const { result } = renderHook(() => useLibrary())
  await tick(0)
  expect(result.current.offline).toBe(false)
  fail = true
  await tick(500)
  expect(result.current.offline).toBe(true)
  expect(result.current.error).toBeNull() // ya había datos: solo aviso discreto
  const before = listCalls
  await tick(60_000)
  const calls = listCalls - before
  expect(calls).toBeLessThan(12) // 500 ms constantes darían 120
  expect(calls).toBeGreaterThan(3)
  fail = false
  await tick(10_000)
  expect(result.current.offline).toBe(false)
})

test('una canción pending sin trabajo se sondea con espera creciente', async () => {
  songs = [makeSong({ status: 'pending' })]
  renderHook(() => useLibrary())
  await tick(0)
  await tick(10_000)
  const before = listCalls
  await tick(60_000)
  expect(listCalls - before).toBeLessThan(12)
})
