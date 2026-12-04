export type Route = { page: 'library' } | { page: 'song'; id: string }

export function parseHash(hash: string): Route {
  const match = /^#\/song\/([^/?#]+)/.exec(hash)
  return match ? { page: 'song', id: decodeURIComponent(match[1]) } : { page: 'library' }
}

