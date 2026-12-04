export type Route = { page: 'library' } | { page: 'song'; id: string }

export function parseHash(hash: string): Route {
  const match = /^#\/song\/([^/?#]+)/.exec(hash)
  if (!match) return { page: 'library' }
  try {
    return { page: 'song', id: decodeURIComponent(match[1]) }
  } catch {
    return { page: 'library' } // malformed escape such as %E0%A4%A: unknown route
  }
}

