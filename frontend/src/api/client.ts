import type { Job, Peaks, Song, SystemInfo, UploadResult } from './types'

/** Extensions accepted by the backend (`POST /api/songs`). */
export const AUDIO_EXTENSIONS = ['.mp3', '.wav', '.flac', '.ogg', '.m4a', '.aac', '.opus', '.aiff']

export class ApiError extends Error {
  readonly status: number
  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, init)
  if (!response.ok) {
    let detail = `HTTP ${response.status}`
    try {
      const body = (await response.json()) as { detail?: unknown }
      if (typeof body.detail === 'string') detail = body.detail
    } catch {
      // Body was not JSON; keep the generic message.
    }
    throw new ApiError(response.status, detail)
  }
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

export const api = {
  listSongs: () => request<Song[]>('/songs'),
  getSong: (id: string) => request<Song>(`/songs/${encodeURIComponent(id)}`),
  uploadSong: (file: File) => {
    const form = new FormData()
    form.append('file', file, file.name)
    return request<UploadResult>('/songs', { method: 'POST', body: form })
  },
  updateSong: (id: string, patch: { title?: string; favorite?: boolean }) =>
    request<Song>(`/songs/${encodeURIComponent(id)}`, json('PATCH', patch)),
  deleteSong: (id: string) => request<void>(`/songs/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  retrySong: (id: string) =>
    request<UploadResult>(`/songs/${encodeURIComponent(id)}/retry`, { method: 'POST' }),
  stemUrl: (id: string, name: string) =>
    `/api/songs/${encodeURIComponent(id)}/stems/${encodeURIComponent(name)}`,
  getPeaks: (id: string) => request<Peaks>(`/songs/${encodeURIComponent(id)}/peaks`),
  listJobs: () => request<Job[]>('/jobs'),
  getJob: (id: string) => request<Job>(`/jobs/${encodeURIComponent(id)}`),
  cancelJob: (id: string) => request<Job>(`/jobs/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  getSystem: () => request<SystemInfo>('/system'),
  shutdown: () => request<{ message: string }>('/shutdown', { method: 'POST' }),
}
