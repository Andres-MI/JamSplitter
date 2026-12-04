/**
 * Pure transport timing for the multitrack player.
 *
 * There is one clock: the AudioContext's `currentTime`. The transport never keeps
 * its own timer. It only remembers, for the current play session, at which context
 * time playback started and from which song offset, and derives the song position
 * from the context time passed in. This keeps every track (and the UI cursor) on
 * the same clock.
 *
 * `rate` is the playback rate applied to every source (1 = normal speed). Song time
 * advances `rate` seconds per second of context time.
 *
 * An optional loop region makes the position wrap inside [start, end) once playback
 * has entered it, matching what AudioBufferSourceNode does natively with
 * `loop`/`loopStart`/`loopEnd`.
 */

export type TransportState = 'stopped' | 'playing' | 'paused'

export interface LoopRegion {
  start: number
  end: number
}

/** Shortest loop the transport accepts, in seconds of song time. */
export const MIN_LOOP_SECONDS = 0.05

export class Transport {
  private _state: TransportState = 'stopped'
  private _duration = 0
  /** Song position while not playing, or where the current play session started. */
  private _offset = 0
  /** Context time at which the current play session starts producing sound. */
  private _startContextTime = 0
  private _rate = 1
  private _loop: LoopRegion | null = null

  get state(): TransportState {
    return this._state
  }

  get duration(): number {
    return this._duration
  }

  get rate(): number {
    return this._rate
  }

  get loop(): LoopRegion | null {
    return this._loop
  }

  setDuration(seconds: number): void {
    this._duration = Math.max(0, seconds)
    this._offset = this.clamp(this._offset)
  }

  /**
   * Starts a play session at context time `when` from the current offset.
   * Returns the song offset the sources must start from.
   */
  play(when: number): number {
    if (this._offset >= this._duration && !this._loop) {
      this._offset = 0
    }
    this._startContextTime = when
    this._state = 'playing'
    return this._offset
  }

  /** Pauses at context time `now`, remembering the position. */
  pause(now: number): number {
    if (this._state === 'playing') {
      this._offset = this.position(now)
    }
    this._state = 'paused'
    return this._offset
  }

  /** Stops and rewinds to the start. */
  stop(): void {
    this._state = 'stopped'
    this._offset = 0
  }

  /**
   * Moves to `seconds`. If playing, a new session starts at context time `when`
   * and the caller must restart the sources from the returned offset.
   */
  seek(seconds: number, when: number): number {
    this._offset = this.clamp(seconds)
    if (this._state === 'playing') {
      this._startContextTime = when
    }
    return this._offset
  }

  /**
   * Changes the playback rate. While playing, the session is re-anchored at `now`
   * so the position stays continuous.
   */
  setRate(rate: number, now: number): void {
    if (!(rate > 0)) throw new RangeError('rate must be > 0')
    if (this._state === 'playing') {
      this._offset = this.position(now)
      this._startContextTime = now
    }
    this._rate = rate
  }

  /**
   * Sets or clears the loop region. While playing, the session is re-anchored at
   * `now` so the wrap arithmetic starts from the current position.
   */
  setLoop(loop: LoopRegion | null, now: number): void {
    if (loop) {
      const start = this.clamp(Math.min(loop.start, loop.end))
      const end = this.clamp(Math.max(loop.start, loop.end))
      if (end - start < MIN_LOOP_SECONDS) {
        throw new RangeError('loop is too short')
      }
      loop = { start, end }
    }
    if (this._state === 'playing') {
      this._offset = this.position(now)
      this._startContextTime = now
    }
    this._loop = loop
  }

  /** Song position (seconds) at context time `now`. */
  position(now: number): number {
    if (this._state !== 'playing') return this._offset
    const elapsed = Math.max(0, now - this._startContextTime) * this._rate
    return this.wrap(this._offset + elapsed)
  }

  /** True once a non-looping session has reached the end of the song. */
  hasEnded(now: number): boolean {
    return this._state === 'playing' && !this._loop && this.position(now) >= this._duration
  }

  private wrap(raw: number): number {
    const loop = this._loop
    // Only wrap once playback is inside the loop (or has crossed its end from
    // inside); starting before the loop plays into it, as the native source does.
    if (loop && this._offset < loop.end && raw >= loop.end) {
      const length = loop.end - loop.start
      return loop.start + ((raw - loop.start) % length)
    }
    return this.clamp(raw)
  }

  private clamp(seconds: number): number {
    if (!Number.isFinite(seconds)) return 0
    return Math.min(Math.max(0, seconds), this._duration)
  }
}
