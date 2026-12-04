import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AudioEngine } from './engine'

// --- Minimal fake Web Audio graph that records what the engine schedules. ---

class FakeParam {
  value = 1
  events: Array<[string, number, number]> = []
  setValueAtTime(v: number, t: number) {
    this.events.push(['set', v, t])
    this.value = v
  }
  linearRampToValueAtTime(v: number, t: number) {
    this.events.push(['ramp', v, t])
    this.value = v
  }
  setTargetAtTime(v: number, t: number) {
    this.events.push(['target', v, t])
    this.value = v
  }
  cancelScheduledValues() {}
}

class FakeNode {
  connections: unknown[] = []
  connect(node: unknown) {
    this.connections.push(node)
  }
  disconnect() {
    this.connections = []
  }
}

class FakeGain extends FakeNode {
  gain = new FakeParam()
}

class FakeSource extends FakeNode {
  buffer: { duration: number } | null = null
  playbackRate = new FakeParam()
  loop = false
  loopStart = 0
  loopEnd = 0
  started: [number, number] | null = null
  stoppedAt: number | null = null
  onended: (() => void) | null = null
  start(when: number, offset: number) {
    this.started = [when, offset]
  }
  stop(when: number) {
    this.stoppedAt = when
  }
}

class FakeContext {
  currentTime = 0
  state: 'running' | 'suspended' | 'closed' = 'running'
  destination = new FakeNode()
  sources: FakeSource[] = []
  createGain() {
    return new FakeGain()
  }
  createBufferSource() {
    const s = new FakeSource()
    this.sources.push(s)
    return s
  }
  async decodeAudioData(data: ArrayBuffer) {
    return { duration: new DataView(data).getFloat64(0) }
  }
  resumeGate: Promise<void> | null = null
  async resume() {
    if (this.resumeGate) await this.resumeGate
    this.state = 'running'
  }
  async close() {
    this.state = 'closed'
  }
}

function fakeFetch(durations: Record<string, number>, failing: string[] = []) {
  return vi.fn(async (url: string) => {
    const name = url.split('/').pop()!
    if (failing.includes(name)) return new Response(null, { status: 404 })
    const buf = new ArrayBuffer(8)
    new DataView(buf).setFloat64(0, durations[name])
    return new Response(buf)
  }) as unknown as typeof fetch
}

const STEMS = ['bass', 'drums', 'guitar']

async function loadedEngine(duration = 60) {
  const context = new FakeContext()
  const durations = Object.fromEntries(STEMS.map((s) => [s, duration]))
  const engine = new AudioEngine({
    createContext: () => context as unknown as AudioContext,
    fetch: fakeFetch(durations),
  })
  await engine.load(STEMS.map((name) => ({ name, url: `/api/x/${name}` })))
  return { engine, context }
}

const active = (c: FakeContext) => c.sources.filter((s) => s.stoppedAt === null)

describe('AudioEngine', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('loads every track and reports duration and progress', async () => {
    const context = new FakeContext()
    const engine = new AudioEngine({
      createContext: () => context as unknown as AudioContext,
      fetch: fakeFetch({ bass: 30, drums: 30 }),
    })
    const progress: number[] = []
    const loaded = vi.fn()
    engine.on('loadprogress', (p) => progress.push(p))
    engine.on('loaded', loaded)
    await engine.load([
      { name: 'bass', url: '/bass' },
      { name: 'drums', url: '/drums' },
    ])
    expect(engine.trackNames).toEqual(['bass', 'drums'])
    expect(engine.duration).toBe(30)
    expect(progress).toEqual([0, 0.5, 1])
    expect(loaded).toHaveBeenCalledWith({ duration: 30, tracks: ['bass', 'drums'] })
  })

  it('reports a failed track as an error', async () => {
    const context = new FakeContext()
    const engine = new AudioEngine({
      createContext: () => context as unknown as AudioContext,
      fetch: fakeFetch({ bass: 30 }, ['drums']),
    })
    const onError = vi.fn()
    engine.on('error', onError)
    await expect(
      engine.load([
        { name: 'bass', url: '/bass' },
        { name: 'drums', url: '/drums' },
      ]),
    ).rejects.toThrow(/drums/)
    expect(onError).toHaveBeenCalledOnce()
  })

  it('starts every track with the same time and offset', async () => {
    const { engine, context } = await loadedEngine()
    context.currentTime = 5
    await engine.play()
    const starts = active(context).map((s) => s.started)
    expect(starts).toHaveLength(3)
    expect(new Set(starts.map((s) => JSON.stringify(s))).size).toBe(1)
    expect(starts[0]![0]).toBeGreaterThan(5)
    expect(starts[0]![1]).toBe(0)
    expect(engine.state).toBe('playing')
  })

  it('pauses all tracks together and resumes from the same position', async () => {
    const { engine, context } = await loadedEngine()
    await engine.play()
    const [when] = active(context)[0].started!
    context.currentTime = when + 7
    engine.pause()
    expect(active(context)).toHaveLength(0)
    expect(engine.position).toBeCloseTo(7)
    context.currentTime = 100
    await engine.play()
    const offsets = active(context).map((s) => s.started![1])
    expect(offsets.every((o) => Math.abs(o - 7) < 1e-9)).toBe(true)
  })

  it('seeking while playing restarts every track at the new offset', async () => {
    const { engine, context } = await loadedEngine()
    await engine.play()
    context.currentTime = 2
    engine.seek(40)
    const current = active(context)
    expect(current).toHaveLength(3)
    expect(current.every((s) => s.started![1] === 40)).toBe(true)
    expect(context.sources.filter((s) => s.stoppedAt !== null)).toHaveLength(3)
  })

  it('applies mute and solo to the track gains', async () => {
    const { engine } = await loadedEngine()
    const gains = () =>
      Object.fromEntries(
        engine.trackNames.map((n) => [
          n,
          // @ts-expect-error reading private state for the test
          engine.tracks.get(n).gain.gain.value,
        ]),
      )
    engine.setVolume('bass', 0.5)
    expect(gains()).toEqual({ bass: 0.5, drums: 1, guitar: 1 })
    engine.setMuted('drums', true)
    expect(gains()).toEqual({ bass: 0.5, drums: 0, guitar: 1 })
    engine.setSoloed('guitar', true)
    expect(gains()).toEqual({ bass: 0, drums: 0, guitar: 1 })
    expect(() => engine.setMuted('nope', true)).toThrow()
  })

  it('applies the playback rate to every source', async () => {
    const { engine, context } = await loadedEngine()
    engine.setRate(0.75)
    await engine.play()
    expect(active(context).every((s) => s.playbackRate.value === 0.75)).toBe(true)
  })

  it('configures native looping on every source', async () => {
    const { engine, context } = await loadedEngine()
    engine.setLoop({ start: 10, end: 20 })
    await engine.play()
    const current = active(context)
    expect(current.every((s) => s.loop && s.loopStart === 10 && s.loopEnd === 20)).toBe(true)
    // Starting outside the loop jumps to its start.
    expect(current.every((s) => s.started![1] === 10)).toBe(true)
  })

  it('emits ended at the end of a non-looping song', async () => {
    const { engine, context } = await loadedEngine(10)
    const ended = vi.fn()
    engine.on('ended', ended)
    await engine.play()
    const [when] = active(context)[0].started!
    context.currentTime = when + 10
    vi.runAllTimers()
    expect(ended).toHaveBeenCalledOnce()
    expect(engine.state).toBe('paused')
    expect(active(context)).toHaveLength(0)
  })

  it('a second play while the context resumes does not start a second session', async () => {
    const { engine, context } = await loadedEngine()
    let open!: () => void
    context.state = 'suspended'
    context.resumeGate = new Promise((r) => (open = r))
    const first = engine.play()
    const second = engine.toggle() // e.g. double click or space bar
    open()
    await Promise.all([first, second])
    expect(context.sources).toHaveLength(3)
    expect(engine.state).toBe('playing')
  })

  it('pausing or disposing while the context resumes cancels the start', async () => {
    const { engine, context } = await loadedEngine()
    let open!: () => void
    context.state = 'suspended'
    context.resumeGate = new Promise((r) => (open = r))
    const pending = engine.play()
    engine.pause()
    open()
    await pending
    expect(context.sources).toHaveLength(0)
    expect(engine.state).not.toBe('playing')

    context.state = 'suspended'
    context.resumeGate = new Promise((r) => (open = r))
    const again = engine.play()
    const disposed = engine.dispose()
    open()
    await expect(again).resolves.toBeUndefined()
    await disposed
    expect(context.sources).toHaveLength(0)
  })

  it('crossfades on seek: old voices fade out on their own nodes while new ones fade in', async () => {
    const { engine, context } = await loadedEngine()
    await engine.play()
    const oldSources = [...context.sources]
    context.currentTime = 3
    engine.seek(20)
    // Each source feeds its own fade node, so the new session's ramp cannot cancel the old one's.
    const oldFades = oldSources.map((s) => s.connections[0] as FakeGain)
    const newFades = active(context).map((s) => s.connections[0] as FakeGain)
    expect(new Set([...oldFades, ...newFades]).size).toBe(6)
    for (const fade of oldFades) expect(fade.gain.events.at(-1)).toEqual(['ramp', 0, expect.any(Number)])
    for (const fade of newFades) {
      expect(fade.gain.events[0][0]).toBe('set')
      expect(fade.gain.events[0][1]).toBe(0)
      expect(fade.gain.events.at(-1)).toEqual(['ramp', 1, expect.any(Number)])
    }
  })

  it('fetches at most two tracks at a time', async () => {
    let inFlight = 0
    let maxInFlight = 0
    const slowFetch = (async () => {
      inFlight += 1
      maxInFlight = Math.max(maxInFlight, inFlight)
      await Promise.resolve()
      await Promise.resolve()
      inFlight -= 1
      const buf = new ArrayBuffer(8)
      new DataView(buf).setFloat64(0, 10)
      return new Response(buf)
    }) as unknown as typeof fetch
    const context = new FakeContext()
    const engine = new AudioEngine({ createContext: () => context as unknown as AudioContext, fetch: slowFetch })
    await engine.load(['a', 'b', 'c', 'd', 'e', 'f'].map((name) => ({ name, url: `/${name}` })))
    expect(engine.trackNames).toEqual(['a', 'b', 'c', 'd', 'e', 'f'])
    expect(maxInFlight).toBe(2)
  })

  it('a newer load cancels an older one', async () => {
    const context = new FakeContext()
    const engine = new AudioEngine({
      createContext: () => context as unknown as AudioContext,
      fetch: fakeFetch({ a: 5, b: 9 }),
    })
    const first = engine.load([{ name: 'a', url: '/a' }])
    const second = engine.load([{ name: 'b', url: '/b' }])
    await Promise.all([first, second])
    expect(engine.trackNames).toEqual(['b'])
    expect(engine.duration).toBe(9)
  })
})
