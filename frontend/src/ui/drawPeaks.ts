/** Draws min/max columns, one per canvas pixel column. */
export function drawPeaks(
  ctx: CanvasRenderingContext2D,
  peaks: number[],
  width: number,
  height: number,
  color: string,
): void {
  ctx.clearRect(0, 0, width, height)
  ctx.fillStyle = color
  const buckets = peaks.length / 2
  if (buckets === 0 || width === 0) return
  const mid = height / 2
  for (let x = 0; x < width; x++) {
    const from = Math.floor((x / width) * buckets)
    const to = Math.max(from + 1, Math.floor(((x + 1) / width) * buckets))
    let lo = 0
    let hi = 0
    for (let i = from; i < to && i < buckets; i++) {
      lo = Math.min(lo, peaks[i * 2])
      hi = Math.max(hi, peaks[i * 2 + 1])
    }
    const y1 = mid - hi * mid
    const y2 = mid - lo * mid
    ctx.fillRect(x, y1, 1, Math.max(1, y2 - y1))
  }
}

