import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type Job, type Song, type SystemInfo } from '../api'

export const POLL_INTERVAL_MS = 500

const isActiveSong = (s: Song) => s.status === 'pending' || s.status === 'processing'

/** Favourites first, then newest first. */
export function sortSongs(songs: Song[]): Song[] {
  return [...songs].sort(
    (a, b) =>
      Number(b.favorite) - Number(a.favorite) || b.created_at.localeCompare(a.created_at),
  )
}

export interface LibraryState {
  songs: Song[]
  jobs: Record<string, Job>
  system: SystemInfo | null
  loaded: boolean
  error: string | null
  refresh: () => Promise<void>
  /** Insert or replace a song (and optionally its job) without waiting for the next poll. */
  upsert: (song: Song, job?: Job) => void
  remove: (id: string) => void
}

/** Song list + live job progress; polls every 500 ms only while something is running. */
export function useLibrary(): LibraryState {
  const [songs, setSongs] = useState<Song[]>([])
  const [jobs, setJobs] = useState<Record<string, Job>>({})
  const [system, setSystem] = useState<SystemInfo | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const alive = useRef(true)

  const refresh = useCallback(async () => {
    try {
      const [list, jobList] = await Promise.all([api.listSongs(), api.listJobs()])
      if (!alive.current) return
      const byId: Record<string, Job> = {}
      for (const job of jobList) {
        if (job.status === 'queued' || job.status === 'running') byId[job.song_id] = job
      }
      setSongs(list)
      setJobs(byId)
      setError(null)
      setLoaded(true)
    } catch (e) {
      if (!alive.current) return
      setError(e instanceof Error ? e.message : String(e))
      setLoaded(true)
    }
  }, [])

  useEffect(() => {
    alive.current = true
    void (async () => {
      await refresh()
    })()
    api
      .getSystem()
      .then((info) => alive.current && setSystem(info))
      .catch(() => undefined)
    return () => {
      alive.current = false
    }
  }, [refresh])

  const active = songs.some(isActiveSong) || Object.keys(jobs).length > 0
  useEffect(() => {
    if (!active) return
    const timer = setInterval(() => void refresh(), POLL_INTERVAL_MS)
    return () => clearInterval(timer)
  }, [active, refresh])

  const upsert = useCallback((song: Song, job?: Job) => {
    setSongs((prev) => [...prev.filter((s) => s.id !== song.id), song])
    if (job) setJobs((prev) => ({ ...prev, [song.id]: job }))
  }, [])

  const remove = useCallback((id: string) => {
    setSongs((prev) => prev.filter((s) => s.id !== id))
    setJobs((prev) => {
      const next = { ...prev }
      delete next[id]
      return next
    })
  }, [])

  return { songs, jobs, system, loaded, error, refresh, upsert, remove }
}
