import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { Job, Song } from '../api'
import { formatDate, formatTime } from './format'

interface Props {
  song: Song
  job?: Job
  onToggleFavorite: (song: Song) => void
  onRename: (song: Song, title: string) => void
  onDelete: (song: Song) => void
  onCancel: (song: Song, job: Job) => void
  onRetry: (song: Song) => void
}

export function SongRow({ song, job, onToggleFavorite, onRename, onDelete, onCancel, onRetry }: Props) {
  const { t } = useTranslation()
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(song.title)
  const [confirming, setConfirming] = useState(false)

  const startEdit = () => {
    setDraft(song.title)
    setEditing(true)
  }
  const commit = () => {
    setEditing(false)
    const title = draft.trim()
    if (title && title !== song.title) onRename(song, title)
  }

  const working = song.status === 'pending' || song.status === 'processing'
  const percent = Math.round((job?.fraction ?? 0) * 100)
  const stageLabel = job
    ? job.status === 'queued' && job.queue_position
      ? t('library.queuePosition', { n: job.queue_position })
      : t(`stage.${job.stage}`, { defaultValue: job.message })
    : t(`status.${song.status}`)

  return (
    <li className="song" data-status={song.status}>
      <button
        type="button"
        className={`icon-btn star${song.favorite ? ' on' : ''}`}
        aria-pressed={song.favorite}
        aria-label={song.favorite ? t('library.unfavorite') : t('library.favorite')}
        onClick={() => onToggleFavorite(song)}
      >
        {song.favorite ? '★' : '☆'}
      </button>

      <div className="song-main">
        {editing ? (
          <form
            className="rename"
            onSubmit={(e) => {
              e.preventDefault()
              commit()
            }}
          >
            <input
              autoFocus
              aria-label={t('library.renameField')}
              value={draft}
              maxLength={200}
              onChange={(e) => setDraft(e.target.value)}
              onBlur={commit}
              onKeyDown={(e) => {
                if (e.key === 'Escape') setEditing(false)
              }}
            />
            <button type="submit" className="btn" onMouseDown={(e) => e.preventDefault()}>
              {t('library.save')}
            </button>
          </form>
        ) : song.status === 'ready' ? (
          <a className="song-title" href={`#/song/${song.id}`} aria-label={t('library.open', { title: song.title })}>
            {song.title}
          </a>
        ) : (
          <span className="song-title">{song.title}</span>
        )}

        <div className="song-meta">
          <span>{formatTime(song.duration_seconds)}</span>
          {song.bpm ? <span>{t('library.bpm', { bpm: Math.round(song.bpm) })}</span> : null}
          <span>{formatDate(song.created_at)}</span>
          <span className={`badge badge-${song.status}`}>{t(`status.${song.status}`)}</span>
        </div>

        {working ? (
          <div className="progress-wrap">
            <div
              className="progress"
              role="progressbar"
              aria-label={stageLabel}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={percent}
            >
              <div className="progress-fill" style={{ width: `${percent}%` }} />
            </div>
            <span className="progress-text">
              {stageLabel}
              {job && job.status === 'running' ? ` · ${percent} %` : ''}
            </span>
          </div>
        ) : null}

        {song.status === 'error' ? (
          <p className="song-error" role="alert">
            {t('library.errorPrefix', { message: song.error ?? '' })}
          </p>
        ) : null}
      </div>

      <div className="song-actions">
        {working && job ? (
          <button type="button" className="btn" onClick={() => onCancel(song, job)}>
            {t('library.cancelJob')}
          </button>
        ) : null}
        {song.status === 'error' ? (
          <button type="button" className="btn primary" onClick={() => onRetry(song)}>
            {t('common.retry')}
          </button>
        ) : null}
        {!editing && !working ? (
          <button type="button" className="btn" onClick={startEdit}>
            {t('library.rename')}
          </button>
        ) : null}
        {confirming ? (
          <span className="confirm" role="group" aria-label={t('library.confirmDelete', { title: song.title })}>
            <span>{t('library.confirmDelete', { title: song.title })}</span>
            <button
              type="button"
              className="btn danger"
              onClick={() => {
                setConfirming(false)
                onDelete(song)
              }}
            >
              {t('library.confirmYes')}
            </button>
            <button type="button" className="btn" onClick={() => setConfirming(false)}>
              {t('library.confirmNo')}
            </button>
          </span>
        ) : !working ? (
          <button type="button" className="btn" onClick={() => setConfirming(true)}>
            {t('library.delete')}
          </button>
        ) : null}
      </div>
    </li>
  )
}
