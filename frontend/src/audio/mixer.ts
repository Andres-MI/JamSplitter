/**
 * Pure mute/solo/volume rules for the mixer.
 *
 * A track is audible when it is not muted and either no track is soloed or the
 * track itself is soloed. Mute wins over solo, so a soloed track can still be
 * silenced. Several tracks can be soloed at once.
 */

export interface TrackMix {
  /** Linear volume, 0..1 (values above 1 are allowed for a small boost). */
  volume: number
  muted: boolean
  soloed: boolean
}

export const DEFAULT_MIX: TrackMix = { volume: 1, muted: false, soloed: false }

export function isAudible(track: TrackMix, anySoloed: boolean): boolean {
  if (track.muted) return false
  return !anySoloed || track.soloed
}

/** Effective linear gain for every track, keyed like the input. */
export function effectiveGains(tracks: Record<string, TrackMix>): Record<string, number> {
  const anySoloed = Object.values(tracks).some((t) => t.soloed)
  const result: Record<string, number> = {}
  for (const [name, track] of Object.entries(tracks)) {
    result[name] = isAudible(track, anySoloed) ? Math.max(0, track.volume) : 0
  }
  return result
}
