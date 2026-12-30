import { client } from 'api-client/client'

client.setConfig({ baseUrl: window.location.origin })

/** An answer that wasn't what we asked for. The message is for the user. */
export class ApiError extends Error {
  readonly status: number | null

  constructor(status: number | null, message: string) {
    // The server writes them with the apostrophe of a typewriter.
    super(message.replace(/(?<=\w)'(?=\w)/g, '’'))
    this.name = 'ApiError'
    this.status = status
  }
}

type Answer<T> = {
  data: T | undefined
  error: unknown
  response?: Response
}

/** The data of an API call. Throws an ApiError when the call failed. */
export async function ask<T>(call: Promise<Answer<T>>): Promise<T> {
  const { data, error, response } = await call
  if (error !== undefined) {
    // It can also break off halfway through a good answer.
    if (!response || response.ok) throw offlineOrAborted(error)
    throw new ApiError(response.status, messageFor(response.status, error))
  }
  return data as T
}

function offlineOrAborted(error: unknown): Error {
  if (error instanceof DOMException && error.name === 'AbortError') return error
  return new ApiError(null, "Can't reach Paperstack. Check your connection and try again.")
}

function messageFor(status: number, error: unknown): string {
  if (typeof error === 'object' && error !== null && 'detail' in error) {
    // FastAPI sends a sentence for our own errors, and a list for invalid input.
    if (typeof error.detail === 'string') return error.detail
  }
  if (status === 401) return 'Your session has ended. Sign in again.'
  if (status === 413) return 'This file is too large.'
  if (status === 422) return "Something in what you entered isn't allowed."
  if (status === 429) return 'That was a lot at once. Wait a minute, then try again.'
  return 'Something went wrong on our side. Try again in a minute.'
}

/** Whether something doesn't exist, or belongs to someone else. An address that was
 *  cut off or mistyped is refused with a 422. */
export function isMissing(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 404 || error.status === 422)
}

export function messageOf(error: unknown): string {
  return error instanceof ApiError ? error.message : 'Something went wrong. Try again.'
}
