import { describe, expect, it } from 'vitest'
import { Transport } from './transport'

function make(duration = 100): Transport {
  const t = new Transport()
  t.setDuration(duration)
  return t
}

describe('Transport', () => {
  it('derives the position from the context clock while playing', () => {
    const t = make()
    expect(t.play(10)).toBe(0)
    expect(t.position(10)).toBe(0)
    expect(t.position(12.5)).toBeCloseTo(2.5)
  })

  it('does not advance before the scheduled start time', () => {
    const t = make()
    t.play(10)
    expect(t.position(9.9)).toBe(0)
  })

  it('pauses and resumes from the same position', () => {
    const t = make()
    t.play(0)
    expect(t.pause(4)).toBeCloseTo(4)
    expect(t.position(50)).toBeCloseTo(4)
    expect(t.play(60)).toBeCloseTo(4)
    expect(t.position(61)).toBeCloseTo(5)
  })

  it('seeks while paused and while playing', () => {
    const t = make()
    t.seek(30, 0)
    expect(t.position(0)).toBe(30)
    t.play(5)
    t.seek(70, 8)
    expect(t.position(8)).toBe(70)
    expect(t.position(9)).toBeCloseTo(71)
  })

  it('clamps seeks to the song', () => {
    const t = make(10)
    t.seek(-3, 0)
    expect(t.position(0)).toBe(0)
    t.seek(99, 0)
    expect(t.position(0)).toBe(10)
    t.seek(Number.NaN, 0)
    expect(t.position(0)).toBe(0)
  })

  it('restarts from the beginning when played at the end', () => {
    const t = make(10)
    t.seek(10, 0)
    expect(t.play(1)).toBe(0)
  })

  it('reports the end of a non-looping session', () => {
    const t = make(10)
    t.play(0)
    expect(t.hasEnded(9.99)).toBe(false)
    expect(t.hasEnded(10)).toBe(true)
    expect(t.position(15)).toBe(10)
  })

  it('applies the playback rate and keeps the position continuous when it changes', () => {
    const t = make()
    t.play(0)
    t.setRate(0.5, 10) // 10 s played at 1x
    expect(t.position(10)).toBeCloseTo(10)
    expect(t.position(14)).toBeCloseTo(12) // 4 s at 0.5x
    expect(() => t.setRate(0, 14)).toThrow(RangeError)
  })

  it('wraps inside a loop region', () => {
    const t = make()
    t.seek(10, 0)
    t.setLoop({ start: 10, end: 14 }, 0)
    t.play(0)
    expect(t.position(3)).toBeCloseTo(13)
    expect(t.position(4)).toBeCloseTo(10)
    expect(t.position(5)).toBeCloseTo(11)
    expect(t.position(9)).toBeCloseTo(11)
    expect(t.hasEnded(1000)).toBe(false)
  })

  it('plays into a loop that starts later and then wraps', () => {
    const t = make()
    t.seek(5, 0)
    t.setLoop({ start: 10, end: 12 }, 0)
    t.play(0)
    expect(t.position(6)).toBeCloseTo(11)
    expect(t.position(7)).toBeCloseTo(10)
  })

  it('wraps correctly at a non-unit rate', () => {
    const t = make()
    t.seek(10, 0)
    t.setLoop({ start: 10, end: 12 }, 0)
    t.setRate(0.5, 0)
    t.play(0)
    expect(t.position(3)).toBeCloseTo(11.5)
    expect(t.position(4)).toBeCloseTo(10)
  })

  it('normalises and validates loops', () => {
    const t = make(20)
    t.setLoop({ start: 15, end: 5 }, 0)
    expect(t.loop).toEqual({ start: 5, end: 15 })
    t.setLoop({ start: 18, end: 50 }, 0)
    expect(t.loop).toEqual({ start: 18, end: 20 })
    expect(() => t.setLoop({ start: 3, end: 3.01 }, 0)).toThrow(RangeError)
    t.setLoop(null, 0)
    expect(t.loop).toBeNull()
  })

  it('stop rewinds to the start', () => {
    const t = make()
    t.play(0)
    t.stop()
    expect(t.state).toBe('stopped')
    expect(t.position(100)).toBe(0)
  })
})
