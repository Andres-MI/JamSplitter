import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type Job, type Song, type SystemInfo } from '../api'

export const POLL_INTERVAL_MS = 500
export const MAX_POLL_DELAY_MS = 10_000
/** A pending song with no job for this long is treated as stuck: poll slowly. */
export const STUCK_PENDING_MS = 10_000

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
  /** The last request failed (server unreachable); polling continues with backoff. */
  offline: boolean
  refresh: () => Promise<void>
  /** Insert or replace a song (and optionally its job) without waiting for the next poll. */
  upsert: (song: Song, job?: Job) => void
  remove: (id: string) => void
}

/** Song list + live job progress; polls (chained, never overlapping) only while something is running. */
export function useLibrary(): LibraryState {
  const [songs, setSongs] = useState<Song[]>([])
  const [jobs, setJobs] = useState<Record<string, Job>>({})
  const [system, setSystem] = useState<SystemInfo | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [offline, setOffline] = useState(false)
  const alive = useRef(true)
  /** Bumped by every local mutation; responses that started before it are stale. */
  const generation = useRef(0)
  const requestSeq = useRef(0)
  const appliedSeq = useRef(0)
  const everLoaded = useRef(false)
  const failures = useRef(0)
  const stuckSince = useRef<number | null>(null)
  const backoff = useRef(0)

  type Outcome = 'ok' | 'stale' | 'failed'
  const refreshOnce = useCallback(async (): Promise<Outcome> => {
    const gen = generation.current
    const seq = ++requestSeq.current
    try {
      const [list, jobList] = await Promise.all([api.listSongs(), api.listJobs()])
      if (!alive.current) return 'stale'
      failures.current = 0
      setOffline(false)
      // Discard answers from before a local mutation or older than one already applied.
      if (gen !== generation.current || seq < appliedSeq.current) return 'stale'
      appliedSeq.current = seq
      const byId: Record<string, Job> = {}
      for (const job of jobList) {
        if (job.status === 'queued' || job.status === 'running') byId[job.song_id] = job
      }
      const stuck = list.some((s) => s.status === 'pending' && !byId[s.id])
      stuckSince.current = stuck ? (stuckSince.current ?? Date.now()) : null
      everLoaded.current = true
      setSongs(list)
      setJobs(byId)
      setError(null)
      setLoaded(true)
      return 'ok'
    } catch (e) {
      if (!alive.current) return 'stale'
      failures.current += 1
      setOffline(true)
      if (!everLoaded.current) setError(e instanceof Error ? e.message : String(e))
      setLoaded(true)
      return 'failed'
    }
  }, [])

  /** Refresh now; if a local mutation raced with it, ask again once. */
  const refresh = useCallback(async () => {
    if ((await refreshOnce()) === 'stale') await refreshOnce()
  }, [refreshOnce])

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
  const polling = active || offline
  useEffect(() => {
    if (!polling) return
    let stopped = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const nextDelay = () => {
      const stuck = stuckSince.current !== null && Date.now() - stuckSince.current > STUCK_PENDING_MS
      if (failures.current > 0 || stuck) backoff.current += 1
      else backoff.current = 0
      return Math.min(POLL_INTERVAL_MS * 2 ** backoff.current, MAX_POLL_DELAY_MS)
    }
    const step = async () => {
      await refreshOnce()
      if (stopped) return
      timer = setTimeout(() => void step(), nextDelay())
    }
    timer = setTimeout(() => void step(), POLL_INTERVAL_MS)
    return () => {
      stopped = true
      clearTimeout(timer)
    }
  }, [polling, refreshOnce])

  const upsert = useCallback((song: Song, job?: Job) => {
    generation.current += 1
    setSongs((prev) => [...prev.filter((s) => s.id !== song.id), song])
    if (job) setJobs((prev) => ({ ...prev, [song.id]: job }))
  }, [])

  const remove = useCallback((id: string) => {
    generation.current += 1
    setSongs((prev) => prev.filter((s) => s.id !== id))
    setJobs((prev) => {
      const next = { ...prev }
      delete next[id]
      return next
    })
  }, [])

  return { songs, jobs, system, loaded, error, offline, refresh, upsert, remove }
}
