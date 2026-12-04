import { useEffect, useRef } from 'react'
import { drawPeaks } from './drawPeaks'

interface Props {
  /** Interleaved min/max pairs. */
  peaks: number[] | undefined
  color: string
  label: string
  dimmed: boolean
  onSeek: (fraction: number) => void
}

const HEIGHT = 64

export function Waveform({ peaks, color, label, dimmed, onSeek }: Props) {
  const box = useRef<HTMLDivElement>(null)
  const canvas = useRef<HTMLCanvasElement>(null)

  useEffect(() => {
    const el = canvas.current
    const parent = box.current
    if (!el || !parent) return
    const draw = () => {
      const dpr = window.devicePixelRatio || 1
      const width = Math.max(1, Math.round(parent.clientWidth * dpr))
      const height = Math.round(HEIGHT * dpr)
      el.width = width
      el.height = height
      const ctx = el.getContext('2d')
      if (ctx && peaks) drawPeaks(ctx, peaks, width, height, color)
    }
    draw()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(draw)
    observer.observe(parent)
    return () => observer.disconnect()
  }, [peaks, color])

  const seekFrom = (clientX: number) => {
    const rect = box.current?.getBoundingClientRect()
    if (!rect || rect.width === 0) return
    onSeek(Math.min(1, Math.max(0, (clientX - rect.left) / rect.width)))
  }

  return (
    <div
      ref={box}
      className={`wave${dimmed ? ' dimmed' : ''}`}
      role="button"
      tabIndex={-1}
      aria-label={label}
      onPointerDown={(e) => {
        e.currentTarget.setPointerCapture?.(e.pointerId)
        seekFrom(e.clientX)
      }}
      onPointerMove={(e) => {
        if (e.buttons === 1) seekFrom(e.clientX)
      }}
    >
      <canvas ref={canvas} style={{ height: HEIGHT }} />
      <div className="cursor" aria-hidden="true" />
    </div>
  )
}
