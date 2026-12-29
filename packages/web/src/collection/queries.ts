import {
  type QueryClient,
  queryOptions,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import {
  type Connections,
  getBriefing,
  getCollectionContents,
  getCollectionTable,
  getConnections,
  type Paper,
  refreshConnections,
} from 'api-client'
import { useEffect, useRef } from 'react'
import { ask } from '@/api'
import { isChanging } from '@/library/papers'

const LOOK_AGAIN_MS = 2500

/** Everything we know about one collection is below this. */
const key = (id: string, ...rest: string[]) => ['collection', id, ...rest]

const path = (id: string) => ({ path: { collection_id: id } })

/** The collection with all its papers, the oldest first. */
export const contentsQuery = (id: string) =>
  queryOptions({
    queryKey: key(id, 'contents'),
    queryFn: ({ signal }) => ask(getCollectionContents({ signal, ...path(id) })),
    refetchInterval: ({ state }) =>
      state.data?.papers.some(isChanging) ? LOOK_AGAIN_MS : false,
  })

export const tableQuery = (id: string) =>
  queryOptions({
    queryKey: key(id, 'table'),
    queryFn: ({ signal }) => ask(getCollectionTable({ signal, ...path(id) })),
    refetchInterval: ({ state }) =>
      state.data?.rows.some((row) => row.state === 'writing') ? LOOK_AGAIN_MS : false,
  })

export const briefingQuery = (id: string) =>
  queryOptions({
    queryKey: key(id, 'briefing'),
    queryFn: ({ signal }) => ask(getBriefing({ signal, ...path(id) })),
    refetchInterval: ({ state }) => (state.data?.state === 'writing' ? LOOK_AGAIN_MS : false),
  })

const connectionsQuery = (id: string) =>
  queryOptions({
    queryKey: key(id, 'connections'),
    queryFn: ({ signal }) => ask(getConnections({ signal, ...path(id) })),
    refetchInterval: ({ state }) => (state.data?.state === 'working' ? LOOK_AGAIN_MS : false),
  })

/** What was made from the summaries may be outdated now. */
export async function refreshInsights(queryClient: QueryClient, id: string) {
  await Promise.all(
    ['contents', 'briefing', 'connections'].map((part) =>
      queryClient.invalidateQueries({ queryKey: key(id, part) }),
    ),
  )
}

/** The connections between the papers. They cost nothing, so they are worked out
 *  again by themselves: once for every visit, so that suggestions don't change while
 *  someone chooses from them. */
export function useConnections(id: string) {
  const queryClient = useQueryClient()
  const query = useQuery(connectionsQuery(id))
  const work = useMutation({
    mutationFn: () => ask(refreshConnections(path(id))),
    onSuccess: (connections) =>
      queryClient.setQueryData<Connections>(connectionsQuery(id).queryKey, connections),
  })

  const { state, is_outdated } = query.data ?? {}
  const isNeeded = is_outdated === true && (state === 'none' || state === 'ready')
  const hasAsked = useRef(false)
  const { mutate } = work
  useEffect(() => {
    if (state === undefined || hasAsked.current) return
    hasAsked.current = true
    if (isNeeded) mutate()
  }, [state, isNeeded, mutate])

  return {
    connections: query.data,
    isWorking: state === 'working' || work.isPending,
    error: query.error ?? work.error,
    hasFailed: state === 'failed',
    again: () => mutate(),
  }
}

export function byId(papers: Paper[]): ReadonlyMap<string, Paper> {
  return new Map(papers.map((paper) => [paper.id, paper]))
}
