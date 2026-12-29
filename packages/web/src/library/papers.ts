import {
  infiniteQueryOptions,
  keepPreviousData,
  type QueryClient,
  queryOptions,
} from '@tanstack/react-query'
import { findPassages, listPapers, type Paper } from 'api-client'
import { ask } from '@/api'
import type { PaperSearch } from '@/library/search'
import { libraryQuery } from '@/queries'

export const PAGE_SIZE = 24
/** Shorter than this, nearly every passage matches. */
export const MIN_PASSAGE_SEARCH = 3

const LOOK_AGAIN_MS = 3000

export function papersQuery(
  { show, q, sort, reverse }: PaperSearch,
  collection: string | undefined,
) {
  const query = { show, collection_id: collection, q, sort, reverse }
  return infiniteQueryOptions({
    queryKey: ['papers', query],
    queryFn: ({ pageParam, signal }) =>
      ask(listPapers({ signal, query: { ...query, offset: pageParam, limit: PAGE_SIZE } })),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => {
      const shown = pages.reduce((sum, page) => sum + page.papers.length, 0)
      return last.papers.length > 0 && shown < last.total ? shown : undefined
    },
    placeholderData: keepPreviousData,
    refetchInterval: ({ state }) =>
      state.data?.pages.some((page) => page.papers.some(isChanging)) ? LOOK_AGAIN_MS : false,
  })
}

export function passagesQuery(q: string, collection: string | undefined) {
  return queryOptions({
    queryKey: ['passages', q, collection],
    queryFn: ({ signal }) =>
      ask(findPassages({ signal, query: { q, collection_id: collection } })),
    enabled: q.length >= MIN_PASSAGE_SEARCH,
    staleTime: 5 * 60_000,
  })
}

/** After papers were added, changed or deleted. */
export async function refreshPapers(queryClient: QueryClient) {
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: ['papers'] }),
    queryClient.invalidateQueries({ queryKey: ['paper'] }),
    queryClient.invalidateQueries({ queryKey: ['collection'] }),
    queryClient.invalidateQueries({ queryKey: ['details'] }),
    queryClient.invalidateQueries({ queryKey: ['bibtex'] }),
    queryClient.invalidateQueries({ queryKey: libraryQuery.queryKey }),
  ])
}

/** The server is busy with it, so it will look different in a moment. */
export function isChanging({ state, summary }: Paper) {
  return state === 'working' || summary === 'writing'
}

export function authorLine({ authors, author_count: count }: Paper): string {
  const others = count - authors.length
  if (others <= 0) return authors.join(', ')
  return `${authors.join(', ')} and ${others} ${others === 1 ? 'other' : 'others'}`
}

export function readingPlace({ pages, last_page: at }: Paper): string {
  if (at === null) return pages === null ? 'unread' : `unread, ${pages} pp.`
  if (pages === null) return `at p. ${at}`
  return at >= pages ? `read, ${pages} pp.` : `at p. ${at} of ${pages}`
}

export function countOf(count: number, one: string, many = `${one}s`): string {
  return `${count} ${count === 1 ? one : many}`
}
