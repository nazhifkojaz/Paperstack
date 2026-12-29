import { type QueryClient, queryOptions } from '@tanstack/react-query'
import {
  type ApiKeyResponse,
  getAccount,
  getModelSources,
  listApiKeys,
  listSessions,
} from 'api-client'
import { ask } from '@/api'
import { creditsQuery, modelsQuery } from '@/queries'

export type KeyProvider = ApiKeyResponse['provider']

export const keysQuery = queryOptions({
  queryKey: ['keys'],
  queryFn: async ({ signal }) => (await ask(listApiKeys({ signal }))).keys,
})

/** Every model that someone can pick, grouped by who pays for it. */
export const sourcesQuery = queryOptions({
  queryKey: ['sources'],
  queryFn: async ({ signal }) => (await ask(getModelSources({ signal }))).sources,
  staleTime: 5 * 60_000,
})

export const accountQuery = queryOptions({
  queryKey: ['account'],
  queryFn: ({ signal }) => ask(getAccount({ signal })),
})

export const sessionsQuery = queryOptions({
  queryKey: ['sessions'],
  queryFn: ({ signal }) => ask(listSessions({ signal })),
})

/** After connecting, checking or removing a key: it decides which models there are, and
 *  removing one gives the picks that used it back to Paperstack. */
export function refreshKeys(queryClient: QueryClient) {
  return Promise.all(
    [keysQuery, sourcesQuery, modelsQuery, creditsQuery].map(({ queryKey }) =>
      queryClient.invalidateQueries({ queryKey }),
    ),
  )
}
