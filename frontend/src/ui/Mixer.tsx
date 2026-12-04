import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, type Peaks } from '../api'
import { AudioEngine, DEFAULT_MIX, isAudible, type TrackMix } from '../audio'
import { formatTime } from './format'
import { TrackRow } from './TrackRow'
import { sortTracks } from './tracks'
import './mixer.css'

interface Props {
  songId: string
  /** Engine factory (tests inject a fake). */
  createEngine?: () => AudioEngine
}

type Phase = { kind: 'loading'; progress: number } | { kind: 'ready' } | { kind: 'error'; message: string }

const isTextField = (el: EventTarget | null) =>
  el instanceof HTMLElement &&
  (el.tagName === 'TEXTAREA' ||
    el.tagName === 'SELECT' ||
    (el.tagName === 'INPUT' && (el as HTMLInputElement).type !== 'range'))

export function Mixer({ songId, createEngine = () => new AudioEngine() }: Props) {
  const { t } = useTranslation()
  const engineRef = useRef<AudioEngine | null>(null)
  const [title, setTitle] = useState('')
  const [phase, setPhase] = useState<Phase>({ kind: 'loading', progress: 0 })
  const [names, setNames] = useState<string[]>([])
  const [mixes, setMixes] = useState<Record<string, TrackMix>>({})
  const [peaks, setPeaks] = useState<Peaks | null>(null)
  const [playing, setPlaying] = useState(false)
  const [duration, setDuration] = useState(0)

  const wrapRef = useRef<HTMLDivElement>(null)
  const timeRef = useRef<HTMLSpanElement>(null)
  const sliderRef = useRef<HTMLInputElement>(null)
  const factory = useRef(createEngine)

  // Load song, stems and peaks; one engine per mount, disposed on exit.
  useEffect(() => {
    const engine = factory.current()
    engineRef.current = engine
    const abort = new AbortController()
    let cancelled = false

    engine.on('state', (s) => setPlaying(s === 'playing'))
    engine.on('loadprogress', (progress) => setPhase({ kind: 'loading', progress }))

    ;(async () => {
      try {
        const song = await api.getSong(songId)
        if (cancelled) return
        setTitle(song.title)
        if (song.status !== 'ready') throw new Error(t('mixer.notReady'))
        const stems = sortTracks(song.stems)
        const peaksPromise = api.getPeaks(songId).catch(() => null)
        await engine.load(
          stems.map((name) => ({ name, url: api.stemUrl(songId, name) })),
          abort.signal,
        )
        if (cancelled) return
        setPeaks(await peaksPromise)
        setNames(stems)
        setMixes(Object.fromEntries(stems.map((n) => [n, { ...DEFAULT_MIX }])))
        setDuration(engine.duration)
        setPhase({ kind: 'ready' })
      } catch (e) {
        if (cancelled) return
        setPhase({ kind: 'error', message: e instanceof Error ? e.message : String(e) })
      }
    })()

    return () => {
      cancelled = true
      abort.abort()
      engineRef.current = null
      void engine.dispose()
    }
  }, [songId, t])

  // Single animation loop: time text, position slider and cursors, no React state.
  useEffect(() => {
    if (phase.kind !== 'ready' || typeof requestAnimationFrame === 'undefined') return
    let frame = 0
    let lastText = ''
    const tick = () => {
      const engine = engineRef.current
      if (engine && duration > 0) {
        const pos = Math.min(engine.position, duration)
        wrapRef.current?.style.setProperty('--pos', String(pos / duration))
        const text = formatTime(pos)
        if (text !== lastText && timeRef.current) {
          timeRef.current.textContent = text
          lastText = text
        }
        const slider = sliderRef.current
        if (slider && document.activeElement !== slider) slider.value = String(pos)
      }
      frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [phase.kind, duration])

  const toggle = () => void engineRef.current?.toggle()

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.code !== 'Space' || isTextField(e.target)) return
      e.preventDefault() // also stops a focused button from "clicking" on Space
      if (e.type === 'keydown' && !e.repeat) toggle()
    }
    window.addEventListener('keydown', onKey)
    window.addEventListener('keyup', onKey)
    return () => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('keyup', onKey)
    }
  }, [])

  const patchMix = (name: string, patch: Partial<TrackMix>) =>
    setMixes((prev) => ({ ...prev, [name]: { ...prev[name], ...patch } }))

  const onMute = (name: string) => {
    const muted = !mixes[name].muted
    engineRef.current?.setMuted(name, muted)
    patchMix(name, { muted })
  }
  const onSolo = (name: string) => {
    const soloed = !mixes[name].soloed
    engineRef.current?.setSoloed(name, soloed)
    patchMix(name, { soloed })
  }
  const onVolume = (name: string, volume: number) => {
    engineRef.current?.setVolume(name, volume)
    patchMix(name, { volume })
  }
  const seekFraction = (f: number) => engineRef.current?.seek(f * duration)

  const anySoloed = Object.values(mixes).some((m) => m.soloed)

  return (
    <section className="mixer" aria-label={title || t('mixer.tracks')}>
      <header className="mixer-header">
        <a className="btn back" href="#/">
          ← {t('common.back')}
        </a>
        <h1>{title}</h1>
      </header>

      {phase.kind === 'loading' ? (
        <div className="mixer-status" role="status">
          <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(phase.progress * 100)} aria-label={t('mixer.loading', { percent: Math.round(phase.progress * 100) })}>
            <div className="progress-fill" style={{ width: `${phase.progress * 100}%` }} />
          </div>
          <p>{t('mixer.loading', { percent: Math.round(phase.progress * 100) })}</p>
        </div>
      ) : null}

      {phase.kind === 'error' ? (
        <p className="notice" role="alert">
          {t('mixer.loadError', { message: phase.message })}
        </p>
      ) : null}

      {phase.kind === 'ready' ? (
        <>
          <div className="transport">
            <button
              type="button"
              className="play-btn"
              aria-label={playing ? t('mixer.pause') : t('mixer.play')}
              aria-pressed={playing}
              onClick={toggle}
            >
              {playing ? '❚❚' : '▶'}
            </button>
            <div className="time">
              <span ref={timeRef} data-testid="current-time">0:00</span>
              <span className="muted"> / </span>
              <span data-testid="total-time">{formatTime(duration)}</span>
            </div>
            <input
              ref={sliderRef}
              type="range"
              className="position"
              min={0}
              max={duration}
              step={0.01}
              defaultValue={0}
              aria-label={t('mixer.position')}
              onChange={(e) => engineRef.current?.seek(Number(e.target.value))}
            />
          </div>

          <div ref={wrapRef} className="tracks-wrap" style={{ '--pos': 0 } as React.CSSProperties}>
            <ul className="tracks" aria-label={t('mixer.tracks')}>
              {names.map((name) => (
                <TrackRow
                  key={name}
                  name={name}
                  mix={mixes[name]}
                  audible={isAudible(mixes[name], anySoloed)}
                  peaks={peaks?.stems[name]}
                  onMute={() => onMute(name)}
                  onSolo={() => onSolo(name)}
                  onVolume={(v) => onVolume(name, v)}
                  onSeek={seekFraction}
                />
              ))}
            </ul>
          </div>
        </>
      ) : null}
    </section>
  )
}
