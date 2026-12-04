/** Display order of stems in the mixer; unknown names go last. */
const ORDER = [
  'bass',
  'guitar',
  'guitar_L',
  'guitar_C',
  'guitar_R',
  'drums',
  'vocals',
  'piano',
  'other',
]

export function sortTracks(names: string[]): string[] {
  const rank = (n: string) => {
    const i = ORDER.indexOf(n)
    return i === -1 ? ORDER.length : i
  }
  return [...names].sort((a, b) => rank(a) - rank(b) || a.localeCompare(b))
}

const COLORS: Record<string, string> = {
  bass: '#5b8def',
  guitar: '#f59e42',
  guitar_L: '#f59e42',
  guitar_C: '#f2c94c',
  guitar_R: '#e8795a',
  drums: '#ef5b5b',
  vocals: '#4ccf8f',
  piano: '#b07cf0',
  other: '#8aa6b8',
}

export function trackColor(name: string): string {
  return COLORS[name] ?? '#8aa6b8'
}
