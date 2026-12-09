import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, ApiError, AUDIO_EXTENSIONS, type Job, type Song } from '../api'
import { SongRow } from './SongRow'
import { sortSongs, useLibrary } from './useLibrary'
import './library.css'

const hasAudioExtension = (name: string) =>
  AUDIO_EXTENSIONS.some((ext) => name.toLowerCase().endsWith(ext))

export function Library() {
  const { t } = useTranslation()
  const lib = useLibrary()
  const [dragging, setDragging] = useState(false)
  const [uploading, setUploading] = useState(0)
  const [notice, setNotice] = useState<string | null>(null)
  const [closed, setClosed] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)

  const fail = (key: string, params: Record<string, string>) => setNotice(t(key, params))
  const msg = (e: unknown) => (e instanceof Error ? e.message : String(e))

  const upload = async (files: File[]) => {
    setNotice(null)
    for (const file of files) {
      if (!hasAudioExtension(file.name)) {
        fail('library.unsupported', { name: file.name })
        continue
      }
      setUploading((n) => n + 1)
      try {
        const { song, job } = await api.uploadSong(file)
        lib.upsert(song, job)
      } catch (e) {
        if (e instanceof ApiError && e.status === 413) fail('library.uploadTooLarge', { name: file.name })
        else if (e instanceof ApiError && e.status === 403) fail('library.uploadForbidden', { name: file.name })
        else fail('library.uploadError', { name: file.name, message: msg(e) })
      } finally {
        setUploading((n) => n - 1)
      }
    }
  }

  const act = async (fn: () => Promise<unknown>) => {
    setNotice(null)
    try {
      await fn()
    } catch (e) {
      fail('library.actionError', { message: msg(e) })
    }
    await lib.refresh()
  }

  const onToggleFavorite = (song: Song) =>
    act(async () => lib.upsert(await api.updateSong(song.id, { favorite: !song.favorite })))
  const onRename = (song: Song, title: string) =>
    act(async () => lib.upsert(await api.updateSong(song.id, { title })))
  const onDelete = (song: Song) =>
    act(async () => {
      await api.deleteSong(song.id)
      lib.remove(song.id)
    })
  const onCancel = (song: Song, job: Job) =>
    act(async () => {
      await api.cancelJob(job.id)
      lib.remove(song.id)
    })
  const onRetry = (song: Song) =>
    act(async () => {
      const { song: next, job } = await api.retrySong(song.id)
      lib.upsert(next, job)
    })

  const onQuit = async () => {
    if (!window.confirm(t('library.quitConfirm'))) return
    setNotice(null)
    try {
      await api.shutdown()
      setClosed(true)
    } catch (e) {
      fail('library.quitError', { message: msg(e) })
    }
  }

  const songs = sortSongs(lib.songs)
  const device = lib.system?.device
  const deviceLabel = !device
    ? null
    : device === 'cpu'
      ? t('system.cpu')
      : device === 'cuda' || device === 'mps'
        ? t('system.gpu')
        : t('system.unknown')

  if (closed) {
    return (
      <section className="library" aria-labelledby="library-title">
        <h1 id="library-title">{t('library.title')}</h1>
        <p className="notice" role="status">
          {t('library.quitDone')}
        </p>
      </section>
    )
  }

  return (
    <section className="library" aria-labelledby="library-title">
      <header className="page-header">
        <h1 id="library-title">{t('library.title')}</h1>
        {deviceLabel ? (
          <span className="device-badge" title={device}>
            {deviceLabel}
          </span>
        ) : null}
      </header>

      <div
        className={`dropzone${dragging ? ' active' : ''}`}
        onDragOver={(e) => {
          e.preventDefault()
          setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault()
          setDragging(false)
          void upload([...e.dataTransfer.files])
        }}
      >
        <p className="dropzone-title">{dragging ? t('library.dropActive') : t('library.dropTitle')}</p>
        <p className="muted">
          {t('library.dropHint', { formats: AUDIO_EXTENSIONS.map((e) => e.slice(1)).join(', ') })}
        </p>
        <button type="button" className="btn primary" onClick={() => inputRef.current?.click()}>
          {t('library.chooseFile')}
        </button>
        <input
          ref={inputRef}
          type="file"
          hidden
          multiple
          data-testid="file-input"
          accept={AUDIO_EXTENSIONS.join(',')}
          onChange={(e) => {
            void upload([...(e.target.files ?? [])])
            e.target.value = ''
          }}
        />
        {uploading > 0 ? <p className="muted" role="status">{t('library.uploading')}</p> : null}
      </div>

      {notice ? (
        <p className="notice" role="alert">
          {notice}
        </p>
      ) : null}
      {lib.offline && !lib.error ? (
        <p className="notice subtle" role="status">
          {t('common.offline')}
        </p>
      ) : null}
      {lib.error ? (
        <p className="notice" role="alert">
          {t('library.loadError', { message: lib.error })}
        </p>
      ) : null}

      {lib.loaded && !lib.error && songs.length === 0 ? (
        <p className="empty">{t('library.empty')}</p>
      ) : null}

      <ul className="song-list">
        {songs.map((song) => (
          <SongRow
            key={song.id}
            song={song}
            job={lib.jobs[song.id]}
            onToggleFavorite={onToggleFavorite}
            onRename={onRename}
            onDelete={onDelete}
            onCancel={onCancel}
            onRetry={onRetry}
          />
        ))}
      </ul>

      <footer className="library-footer">
        <button type="button" className="btn quiet" onClick={() => void onQuit()}>
          {t('library.quit')}
        </button>
      </footer>
    </section>
  )
}
