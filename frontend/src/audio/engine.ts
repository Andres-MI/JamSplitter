/**
 * Multitrack player on a single AudioContext.
 *
 * Graph:  source → session fade ─→ track gain (volume × mute/solo) ─┐
 *         (one source and fade per track and play session)          ├→ master → destination
 *                                                                   ┘
 *
 * Synchronisation rule: every play session creates one AudioBufferSourceNode per
 * track and starts all of them with the same `when` and the same offset, on the
 * same AudioContext clock. Pausing or seeking always ends the session (all
 * sources stop together) and seeking while playing starts a new one. Nothing ever
 * nudges a single track, so tracks cannot drift apart.
 *
 * Each session has its own fade nodes, so an ending session fades out while the
 * next one fades in without either cancelling the other's ramp (no clicks on seek).
 *
 * Positions come from `Transport`, derived from `context.currentTime`; there is
 * no separate timer.
 */

import { DEFAULT_MIX, effectiveGains, type TrackMix } from './mixer'
import { Transport, type LoopRegion, type TransportState } from './transport'

/** Delay between asking to play and the first sample, so all sources start together. */
const START_LOOKAHEAD = 0.03
/** Fade length used on start/stop/seek to avoid clicks. */
const FADE_SECONDS = 0.008
/** Time constant for volume/mute changes. */
const GAIN_TIME_CONSTANT = 0.01
/** Sample rate of the stems produced by the backend; matching it avoids resampling. */
const STEM_SAMPLE_RATE = 44100
/** Tracks fetched/decoded at the same time, to bound peak memory while loading. */
const LOAD_CONCURRENCY = 2

export interface TrackSource {
  /** Stable track name, e.g. "bass". */
  name: string
  url: string
}

export interface EngineEvents {
  state: TransportState
  /** Fraction 0..1 of tracks fetched and decoded. */
  loadprogress: number
  loaded: { duration: number; tracks: string[] }
  ended: undefined
  error: Error
}

type Listener<T> = (payload: T) => void

interface Track {
  name: string
  buffer: AudioBuffer
  gain: GainNode
  mix: TrackMix
}

interface Voice {
  source: AudioBufferSourceNode
  fade: GainNode
}

export interface EngineOptions {
  /** Factory for the AudioContext (tests inject a fake). */
  createContext?: () => AudioContext
  /** Fetch implementation (tests inject a fake). */
  fetch?: typeof fetch
}

function defaultContext(): AudioContext {
  try {
    return new AudioContext({ sampleRate: STEM_SAMPLE_RATE, latencyHint: 'interactive' })
  } catch {
    // Some browsers reject a forced sample rate; fall back to the device rate.
    return new AudioContext()
  }
}

/** Runs `fn` over `items` with at most `limit` calls in flight, keeping order. */
async function mapLimited<T, R>(items: T[], limit: number, fn: (item: T) => Promise<R>): Promise<R[]> {
  const results = new Array<R>(items.length)
  let next = 0
  const workers = Array.from({ length: Math.min(limit, items.length) }, async () => {
    while (next < items.length) {
      const index = next++
      results[index] = await fn(items[index])
    }
  })
  await Promise.all(workers)
  return results
}

export class AudioEngine {
  readonly transport = new Transport()

  private context: AudioContext | null = null
  private master: GainNode | null = null
  private tracks = new Map<string, Track>()
  private voices: Voice[] = []
  /** Increments on every stop/start; stale timers and async play() calls check it. */
  private session = 0
  /** Set while play() awaits context.resume(), so a second call is ignored. */
  private starting: Promise<void> | null = null
  private endTimer: ReturnType<typeof setTimeout> | null = null
  private loadToken = 0
  private listeners: { [K in keyof EngineEvents]?: Set<Listener<EngineEvents[K]>> } = {}
  private readonly createContext: () => AudioContext
  private readonly fetchFn: typeof fetch

  constructor(options: EngineOptions = {}) {
    this.createContext = options.createContext ?? defaultContext
    this.fetchFn = options.fetch ?? ((...args) => fetch(...args))
  }

  // ---------------------------------------------------------------- events

  on<K extends keyof EngineEvents>(event: K, listener: Listener<EngineEvents[K]>): () => void {
    let set = this.listeners[event] as Set<Listener<EngineEvents[K]>> | undefined
    if (!set) {
      set = new Set()
      ;(this.listeners as Record<string, unknown>)[event] = set
    }
    set.add(listener)
    return () => set.delete(listener)
  }

  private emit<K extends keyof EngineEvents>(event: K, payload: EngineEvents[K]): void {
    const set = this.listeners[event] as Set<Listener<EngineEvents[K]>> | undefined
    set?.forEach((listener) => listener(payload))
  }

  // ---------------------------------------------------------------- loading

  /**
   * Fetches and decodes every track, replacing whatever was loaded. A newer call
   * to `load` (or `dispose`) cancels an older one still in progress.
   */
  async load(sources: TrackSource[], signal?: AbortSignal): Promise<void> {
    const token = ++this.loadToken
    this.stopVoices()
    this.transport.stop()
    this.emit('state', this.transport.state)
    this.disconnectTracks()

    const context = this.ensureContext()
    let done = 0
    this.emit('loadprogress', 0)

    try {
      const decoded = await mapLimited(sources, LOAD_CONCURRENCY, async (source) => {
        if (token !== this.loadToken) return null
        const response = await this.fetchFn(source.url, { signal })
        if (!response.ok) {
          throw new Error(`No se pudo cargar la pista "${source.name}" (HTTP ${response.status})`)
        }
        const data = await response.arrayBuffer()
        if (token !== this.loadToken) return null
        const buffer = await context.decodeAudioData(data)
        done += 1
        if (token === this.loadToken) this.emit('loadprogress', done / sources.length)
        return { name: source.name, buffer }
      })
      if (token !== this.loadToken || this.context !== context) return

      const tracks = decoded.filter((d): d is { name: string; buffer: AudioBuffer } => d !== null)
      for (const { name, buffer } of tracks) {
        const gain = context.createGain()
        gain.connect(this.master!)
        this.tracks.set(name, { name, buffer, gain, mix: { ...DEFAULT_MIX } })
      }
      // Stems are aligned and equally long; use the longest in case a decoder pads.
      const duration = Math.max(0, ...tracks.map((d) => d.buffer.duration))
      this.transport.setDuration(duration)
      this.applyMix(true)
      this.emit('loaded', { duration, tracks: tracks.map((d) => d.name) })
    } catch (error) {
      if (token !== this.loadToken) return
      const err = error instanceof Error ? error : new Error(String(error))
      this.emit('error', err)
      throw err
    }
  }

  get trackNames(): string[] {
    return [...this.tracks.keys()]
  }

  get duration(): number {
    return this.transport.duration
  }

  get state(): TransportState {
    return this.transport.state
  }

  // ---------------------------------------------------------------- transport

  /** Current song position in seconds, from the AudioContext clock. */
  get position(): number {
    return this.transport.position(this.now())
  }

  /**
   * Starts playback. Safe to call repeatedly: while the context is resuming,
   * further calls wait for the same start instead of creating a second session.
   */
  play(): Promise<void> {
    if (this.starting) return this.starting
    if (this.transport.state === 'playing' || this.tracks.size === 0) return Promise.resolve()
    const context = this.ensureContext()
    const session = this.session
    const loadToken = this.loadToken
    this.starting = (async () => {
      try {
        if (context.state !== 'running') await context.resume()
        // Anything that happened meanwhile (pause, seek, load, dispose) wins.
        if (
          this.context !== context ||
          this.loadToken !== loadToken ||
          this.session !== session ||
          this.tracks.size === 0 ||
          this.transport.state === 'playing'
        ) {
          return
        }
        this.startSession()
        this.emit('state', this.transport.state)
      } finally {
        this.starting = null
      }
    })()
    return this.starting
  }

  pause(): void {
    // Invalidate a start still waiting for resume().
    this.session += 1
    if (this.transport.state !== 'playing') return
    this.transport.pause(this.now())
    this.stopVoices()
    this.emit('state', this.transport.state)
  }

  stop(): void {
    this.stopVoices()
    this.transport.stop()
    this.emit('state', this.transport.state)
  }

  async toggle(): Promise<void> {
    if (this.transport.state === 'playing') this.pause()
    else await this.play()
  }

  seek(seconds: number): void {
    if (this.transport.state === 'playing') {
      this.stopVoices()
      this.transport.seek(seconds, 0)
      this.startSession()
    } else {
      this.transport.seek(seconds, 0)
    }
  }

  /**
   * Playback rate for every track. On its own this also changes pitch; the
   * pitch compensation is added later in the chain (phase 4).
   */
  setRate(rate: number): void {
    const now = this.now()
    this.transport.setRate(rate, now)
    for (const { source } of this.voices) {
      source.playbackRate.setValueAtTime(rate, now)
    }
    this.rescheduleEnd()
  }

  /**
   * Sets or clears an A-B loop. Looping is done natively by every source
   * (`loop`/`loopStart`/`loopEnd`), so it is sample-accurate and shared.
   */
  setLoop(loop: LoopRegion | null): void {
    this.transport.setLoop(loop, this.now())
    if (this.transport.state === 'playing') {
      // Restart the session so every source gets the same loop settings at once.
      const position = this.transport.position(this.now())
      this.stopVoices()
      this.transport.seek(position, 0)
      this.startSession()
    }
  }

  // ---------------------------------------------------------------- mixer

  setVolume(track: string, volume: number): void {
    this.updateMix(track, { volume })
  }

  setMuted(track: string, muted: boolean): void {
    this.updateMix(track, { muted })
  }

  setSoloed(track: string, soloed: boolean): void {
    this.updateMix(track, { soloed })
  }

  getMix(track: string): TrackMix | undefined {
    const t = this.tracks.get(track)
    return t ? { ...t.mix } : undefined
  }

  setMasterVolume(volume: number): void {
    if (!this.master || !this.context) return
    this.master.gain.setTargetAtTime(Math.max(0, volume), this.context.currentTime, GAIN_TIME_CONSTANT)
  }

  // ---------------------------------------------------------------- lifecycle

  async dispose(): Promise<void> {
    this.loadToken += 1
    this.session += 1
    this.stopVoices()
    this.disconnectTracks()
    this.listeners = {}
    const context = this.context
    this.context = null
    this.master = null
    if (context && context.state !== 'closed') await context.close()
  }

  // ---------------------------------------------------------------- internals

  private now(): number {
    return this.context?.currentTime ?? 0
  }

  private ensureContext(): AudioContext {
    if (!this.context) {
      const context = this.createContext()
      const master = context.createGain()
      master.connect(context.destination)
      this.context = context
      this.master = master
    }
    return this.context
  }

  private startSession(): void {
    const context = this.context!
    const when = context.currentTime + START_LOOKAHEAD
    let offset = this.transport.play(when)
    const loop = this.transport.loop
    // A loop only takes effect from inside it; starting outside jumps to its start.
    if (loop && (offset < loop.start || offset >= loop.end)) {
      this.transport.seek(loop.start, when)
      offset = loop.start
    }
    this.session += 1

    for (const track of this.tracks.values()) {
      const fade = context.createGain()
      fade.gain.setValueAtTime(0, when)
      fade.gain.linearRampToValueAtTime(1, when + FADE_SECONDS)
      fade.connect(track.gain)

      const source = context.createBufferSource()
      source.buffer = track.buffer
      source.playbackRate.value = this.transport.rate
      if (loop) {
        source.loop = true
        source.loopStart = loop.start
        source.loopEnd = loop.end
      }
      source.connect(fade)
      source.start(when, offset)
      this.voices.push({ source, fade })
    }
    this.rescheduleEnd()
  }

  /** Fades out and stops every voice of the current session together. */
  private stopVoices(): void {
    this.clearEndTimer()
    const voices = this.voices
    this.voices = []
    if (voices.length === 0) return
    this.session += 1
    const context = this.context
    if (!context) return
    const now = context.currentTime
    const stopAt = now + FADE_SECONDS + 0.002
    for (const { source, fade } of voices) {
      // Ramp from wherever this voice's fade is (it may still be fading in).
      fade.gain.cancelScheduledValues(now)
      fade.gain.setValueAtTime(fade.gain.value, now)
      fade.gain.linearRampToValueAtTime(0, now + FADE_SECONDS)
      try {
        source.stop(stopAt)
      } catch {
        // Already stopped.
      }
      // Disconnect after the stop time so the fade-out is still heard.
      source.onended = () => {
        source.disconnect()
        fade.disconnect()
      }
    }
  }

  /** Schedules the "ended" check for a non-looping session. */
  private rescheduleEnd(): void {
    this.clearEndTimer()
    if (this.transport.state !== 'playing' || this.transport.loop) return
    const remaining = (this.duration - this.position) / this.transport.rate
    const session = this.session
    this.endTimer = setTimeout(
      () => {
        if (session !== this.session) return
        if (this.transport.hasEnded(this.now())) {
          this.stopVoices()
          this.transport.pause(this.now())
          this.transport.seek(this.duration, 0)
          this.emit('state', this.transport.state)
          this.emit('ended', undefined)
        } else {
          this.rescheduleEnd()
        }
      },
      Math.max(0, remaining * 1000 + START_LOOKAHEAD * 1000),
    )
  }

  private clearEndTimer(): void {
    if (this.endTimer !== null) {
      clearTimeout(this.endTimer)
      this.endTimer = null
    }
  }

  private updateMix(name: string, patch: Partial<TrackMix>): void {
    const track = this.tracks.get(name)
    if (!track) throw new Error(`Pista desconocida: ${name}`)
    track.mix = { ...track.mix, ...patch }
    this.applyMix(false)
  }

  private applyMix(immediate: boolean): void {
    if (!this.context) return
    const mixes: Record<string, TrackMix> = {}
    for (const track of this.tracks.values()) mixes[track.name] = track.mix
    const gains = effectiveGains(mixes)
    const now = this.context.currentTime
    for (const track of this.tracks.values()) {
      const target = gains[track.name]
      if (immediate) track.gain.gain.value = target
      else track.gain.gain.setTargetAtTime(target, now, GAIN_TIME_CONSTANT)
    }
  }

  private disconnectTracks(): void {
    for (const track of this.tracks.values()) {
      track.gain.disconnect()
    }
    this.tracks.clear()
    this.transport.setDuration(0)
  }
}
