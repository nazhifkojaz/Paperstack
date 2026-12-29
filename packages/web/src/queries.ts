import { MutationCache, QueryCache, QueryClient, queryOptions } from '@tanstack/react-query'
import { getLibrary, getLlmPreferences, getMe, getQuota } from 'api-client'
import { ApiError, ask } from '@/api'

export function isSignedOut(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401
}

/** Keeps answers of the API, and asks again when they may have changed. */
export function createQueryClient(onSignedOut: () => void) {
  const check = (error: Error) => {
    if (isSignedOut(error)) onSignedOut()
  }
  return new QueryClient({
    queryCache: new QueryCache({
      onError: (error, { queryKey }) => {
        // The router asks who is signed in, and sends people to the login page
        // itself. Doing it here too would go round in circles.
        if (queryKey[0] !== meQuery.queryKey[0]) check(error)
      },
    }),
    mutationCache: new MutationCache({ onError: check }),
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        // Asking again only helps when the connection or the server failed.
        retry: (failures, error) =>
          failures < 2 &&
          error instanceof ApiError &&
          (error.status === null || error.status >= 500),
      },
    },
  })
}

export const meQuery = queryOptions({
  queryKey: ['me'],
  queryFn: ({ signal }) => ask(getMe({ signal })),
  staleTime: 5 * 60_000,
})

export const libraryQuery = queryOptions({
  queryKey: ['library'],
  queryFn: ({ signal }) => ask(getLibrary({ signal })),
})

export const creditsQuery = queryOptions({
  queryKey: ['credits'],
  queryFn: ({ signal }) => ask(getQuota({ signal })),
})

/** The models that the user has picked, for conversations and for analysing papers. */
export const modelsQuery = queryOptions({
  queryKey: ['models'],
  queryFn: ({ signal }) => ask(getLlmPreferences({ signal })),
})
