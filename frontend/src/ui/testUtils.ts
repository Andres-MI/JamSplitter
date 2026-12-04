import { vi } from 'vitest'
import type { Job, Song } from '../api'

export function makeSong(over: Partial<Song> = {}): Song {
  return {
    id: 'a1',
    title: 'Mi canción',
    original_filename: 'cancion.mp3',
    status: 'ready',
    error: null,
    favorite: false,
    bpm: null,
    duration_seconds: 125,
    device: 'cpu',
    created_at: '2026-01-02T10:00:00+00:00',
    stems: ['bass', 'drums', 'vocals', 'guitar', 'piano', 'other'],
    mixer_state: null,
    ...over,
  }
}

export function makeJob(over: Partial<Job> = {}): Job {
  return {
    id: 'j1',
    song_id: 'a1',
    status: 'running',
    stage: 'separating',
    fraction: 0.4,
    message: '',
    error: null,
    queue_position: null,
    ...over,
  }
}

export type Handler = (url: string, init: RequestInit | undefined) => unknown | Promise<unknown>

/** Stubs global fetch with a handler returning JSON bodies (or a Response). */
export function stubFetch(handler: Handler) {
  const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const result = await handler(url, init)
    if (result instanceof Response) return result
    if (result === undefined) return new Response(null, { status: 204 })
    return new Response(JSON.stringify(result), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  })
  vi.stubGlobal('fetch', mock)
  return mock
}

export const callsTo = (mock: ReturnType<typeof stubFetch>, method: string, pattern: RegExp) =>
  mock.mock.calls.filter(
    ([url, init]) => ((init as RequestInit | undefined)?.method ?? 'GET') === method && pattern.test(String(url)),
  )
