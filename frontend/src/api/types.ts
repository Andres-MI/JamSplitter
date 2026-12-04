export type SongStatus = 'pending' | 'processing' | 'ready' | 'error'

export interface Song {
  id: string
  title: string
  original_filename: string
  status: SongStatus
  error: string | null
  favorite: boolean
  bpm: number | null
  duration_seconds: number | null
  device: string | null
  created_at: string
  stems: string[]
  mixer_state: Record<string, unknown> | null
}

export type JobStatus = 'queued' | 'running' | 'done' | 'error' | 'cancelled'

export interface Job {
  id: string
  song_id: string
  status: JobStatus
  stage: string
  fraction: number
  message: string
  error: string | null
  queue_position: number | null
}

export interface SystemInfo {
  version: string
  device: string
  model_ready: boolean
  queued_jobs: number
}

export interface Peaks {
  version: number
  rate: number
  duration_seconds: number
  /** Interleaved min/max pairs per bucket. */
  stems: Record<string, number[]>
}

export interface UploadResult {
  song: Song
  job: Job
}
