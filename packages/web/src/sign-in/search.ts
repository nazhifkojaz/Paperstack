/** What the address of the login page can say. */
export type LoginSearch = {
  error?: string
  /** Where someone wanted to go when they had to sign in first. */
  next?: string
}

export function readLoginSearch({ error, next }: Record<string, unknown>): LoginSearch {
  return {
    ...(typeof error === 'string' && { error }),
    // The server checks this again before it sends anyone there.
    ...(typeof next === 'string' && /^\/(?![/\\])/.test(next) && next !== '/' && { next }),
  }
}
