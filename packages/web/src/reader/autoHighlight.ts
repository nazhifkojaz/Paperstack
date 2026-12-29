import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  analyzePaper,
  type AutoHighlightCacheResponse,
  type AutoHighlightRequest,
  cancelCacheEntry,
  listCache,
} from 'api-client'
import { useEffect, useRef } from 'react'
import { ask } from '@/api'
import { highlightsQuery } from '@/reader/highlights'
import { creditsQuery } from '@/queries'

const POLL_MS = 2000
/** What the server takes at once. */
export const MOST_PAGES = 100

const isRunning = ({ status }: AutoHighlightCacheResponse) =>
  status === 'pending' || status === 'running'

export type AutoHighlighting = ReturnType<typeof useAutoHighlighting>

/** A model that highlights the key passages. The server goes on with it when this
 *  page is closed, and what it has found appears bit by bit. */
export function useAutoHighlighting(paperId: string) {
  const queryClient = useQueryClient()
  const queryKey = ['auto-highlighting', paperId]
  const { data: runs } = useQuery({
    queryKey,
    queryFn: ({ signal }) => ask(listCache({ signal, path: { pdf_id: paperId } })),
    refetchInterval: ({ state }) => (state.data?.some(isRunning) ? POLL_MS : false),
  })
  const refresh = () => queryClient.invalidateQueries({ queryKey })

  const start = useMutation({
    mutationFn: (how: Omit<AutoHighlightRequest, 'pdf_id'>) =>
      ask(analyzePaper({ body: { pdf_id: paperId, ...how } })),
    onSuccess: refresh,
  })
  const cancel = useMutation({
    mutationFn: (id: string) =>
      ask(cancelCacheEntry({ path: { cache_id: id }, query: { keep: true } })),
    onSettled: refresh,
  })

  const progress = runs?.map(({ id, status, progress_pct }) => [id, status, progress_pct])
  const now = progress?.join()
  const before = useRef(now)
  useEffect(() => {
    if (before.current !== undefined && before.current !== now) {
      const { queryKey } = highlightsQuery(paperId)
      void queryClient.invalidateQueries({ queryKey })
      void queryClient.invalidateQueries({ queryKey: creditsQuery.queryKey })
    }
    before.current = now
  }, [now, paperId, queryClient])

  return {
    runs,
    running: runs?.find(isRunning),
    /** The one that was started here, however it went. */
    latest: runs?.find(({ id }) => id === start.data?.cache_id),
    start,
    cancel,
  }
}

/** Reads "1-4, 9" as pages. Null if it is something else, or not in the paper. */
export function readPages(typed: string, pageCount: number): number[] | null {
  const pages = new Set<number>()
  for (const part of typed.split(',')) {
    const [, first, last] = /^\s*(\d+)\s*(?:[-–]\s*(\d+)\s*)?$/.exec(part) ?? []
    const from = Number(first)
    const to = Number(last ?? first)
    if (!first || from < 1 || to > pageCount || from > to) return null
    for (let page = from; page <= to; page++) pages.add(page)
  }
  return [...pages].sort((one, two) => one - two)
}
