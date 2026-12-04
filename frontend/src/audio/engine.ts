/**
 * Multitrack player on a single AudioContext.
 *
 * Graph:  source (per track) → track gain (volume × mute/solo) ─┐
 *                                                               ├→ master → fade → destination
 *         (one chain per track)                                 ┘
 *
 * Synchronisation rule: every play session creates one AudioBufferSourceNode per
 * track and starts all of them with the same `when` and the same offset, on the
 * same AudioContext clock. Pausing or seeking always ends the session (all
 * sources stop together) and seeking while playing starts a new one. Nothing ever
 * nudges a single track, so tracks cannot drift apart.
 *
 * Positions come from `Transport`, derived from `context.currentTime`; there is
 * no separate timer. Short gain ramps avoid clicks on start, stop and mix changes.
 */

import { DEFAULT_MIX, effectiveGains, type TrackMix } from './mixer'
import { Transport, type LoopRegion, type TransportState } from './transport'

/** Delay between asking to play and the first sample, so all sources start together. */
const START_LOOKAHEAD = 0.03
/** Fade length used on start/stop/seek to avoid clicks. */
const FADE_SECONDS = 0.008
/** Time constant for volume/mute changes. */
const GAIN_TIME_CONSTANT = 0.01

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

export interface EngineOptions {
  /** Factory for the AudioContext (tests inject a fake). */
  createContext?: () => AudioContext
  /** Fetch implementation (tests inject a fake). */
  fetch?: typeof fetch
}

export class AudioEngine {
  readonly transport = new Transport()

  private context: AudioContext | null = null
  private master: GainNode | null = null
  private fade: GainNode | null = null
  private tracks = new Map<string, Track>()
  private sources: AudioBufferSourceNode[] = []
  private session = 0
  private endTimer: ReturnType<typeof setTimeout> | null = null
  private loadToken = 0
  private listeners: { [K in keyof EngineEvents]?: Set<Listener<EngineEvents[K]>> } = {}
  private readonly createContext: () => AudioContext
  private readonly fetchFn: typeof fetch

  constructor(options: EngineOptions = {}) {
    this.createContext = options.createContext ?? (() => new AudioContext())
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
   * to `load` cancels an older one still in progress.
   */
  async load(sources: TrackSource[], signal?: AbortSignal): Promise<void> {
    const token = ++this.loadToken
    this.stopSources()
    this.transport.stop()
    this.emit('state', this.transport.state)
    this.disconnectTracks()

    const context = this.ensureContext()
    let done = 0
    this.emit('loadprogress', 0)

    try {
      const decoded = await Promise.all(
        sources.map(async (source) => {
          const response = await this.fetchFn(source.url, { signal })
          if (!response.ok) {
            throw new Error(`No se pudo cargar la pista "${source.name}" (HTTP ${response.status})`)
          }
          const data = await response.arrayBuffer()
          const buffer = await context.decodeAudioData(data)
          done += 1
          if (token === this.loadToken) this.emit('loadprogress', done / sources.length)
          return { name: source.name, buffer }
        }),
      )
      if (token !== this.loadToken) return

      for (const { name, buffer } of decoded) {
        const gain = context.createGain()
        gain.connect(this.master!)
        this.tracks.set(name, { name, buffer, gain, mix: { ...DEFAULT_MIX } })
      }
      // Stems are aligned and equally long; use the longest in case a decoder pads.
      const duration = Math.max(0, ...decoded.map((d) => d.buffer.duration))
      this.transport.setDuration(duration)
      this.applyMix(true)
      this.emit('loaded', { duration, tracks: decoded.map((d) => d.name) })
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

  async play(): Promise<void> {
    if (this.transport.state === 'playing' || this.tracks.size === 0) return
    const context = this.ensureContext()
    if (context.state === 'suspended') await context.resume()
    this.startSession()
    this.emit('state', this.transport.state)
  }

  pause(): void {
    if (this.transport.state !== 'playing') return
    this.transport.pause(this.now())
    this.stopSources()
    this.emit('state', this.transport.state)
  }

  stop(): void {
    this.stopSources()
    this.transport.stop()
    this.emit('state', this.transport.state)
  }

  async toggle(): Promise<void> {
    if (this.transport.state === 'playing') this.pause()
    else await this.play()
  }

  seek(seconds: number): void {
    if (this.transport.state === 'playing') {
      this.stopSources()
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
    for (const source of this.sources) {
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
      this.stopSources()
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
    this.stopSources()
    this.disconnectTracks()
    this.listeners = {}
    const context = this.context
    this.context = null
    this.master = null
    this.fade = null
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
      const fade = context.createGain()
      fade.gain.value = 0
      master.connect(fade)
      fade.connect(context.destination)
      this.context = context
      this.master = master
      this.fade = fade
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

    const fade = this.fade!.gain
    fade.cancelScheduledValues(context.currentTime)
    fade.setValueAtTime(0, when)
    fade.linearRampToValueAtTime(1, when + FADE_SECONDS)

    for (const track of this.tracks.values()) {
      const source = context.createBufferSource()
      source.buffer = track.buffer
      source.playbackRate.value = this.transport.rate
      if (loop) {
        source.loop = true
        source.loopStart = loop.start
        source.loopEnd = loop.end
      }
      source.connect(track.gain)
      source.start(when, offset)
      this.sources.push(source)
    }
    this.rescheduleEnd()
  }

  /** Stops every source of the current session together, with a short fade. */
  private stopSources(): void {
    this.clearEndTimer()
    if (this.sources.length === 0 || !this.context || !this.fade) {
      this.sources = []
      return
    }
    const now = this.context.currentTime
    const fade = this.fade.gain
    fade.cancelScheduledValues(now)
    fade.setValueAtTime(fade.value, now)
    fade.linearRampToValueAtTime(0, now + FADE_SECONDS)
    const stopAt = now + FADE_SECONDS + 0.002
    for (const source of this.sources) {
      try {
        source.stop(stopAt)
      } catch {
        // Already stopped.
      }
      // Disconnect after the stop time so the fade-out is still heard.
      source.onended = () => source.disconnect()
    }
    this.sources = []
    this.session += 1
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
          this.stopSources()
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
