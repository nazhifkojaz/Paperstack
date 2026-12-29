import { type PaperSearch, readPaperSearch } from '@/library/search'

export const TABS = ['papers', 'compare', 'map', 'insights'] as const
export type Tab = (typeof TABS)[number]

/** What the address of a collection can say. */
export type CollectionSearch = PaperSearch & {
  tab?: Exclude<Tab, 'papers'>
  chat?: true
  /** The one that was picked on the map or in the insights. */
  paper?: string
}

const ID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i

export function readCollectionSearch(search: Record<string, unknown>): CollectionSearch {
  const tab = (['compare', 'map', 'insights'] as const).find((name) => name === search.tab)
  return {
    ...readPaperSearch(search),
    ...(tab && { tab }),
    ...(search.chat === true && { chat: true }),
    ...(typeof search.paper === 'string' && ID.test(search.paper) && { paper: search.paper }),
  }
}

const OLD_TABS: Record<string, CollectionSearch['tab']> = {
  compare: 'compare',
  timeline: 'map',
  graph: 'map',
  insights: 'insights',
  discover: 'insights',
}

/** The same for an address of the first version, which had more tabs. */
export function readOldTab({ tab }: Record<string, unknown>): Pick<CollectionSearch, 'tab'> {
  const now = typeof tab === 'string' ? OLD_TABS[tab] : undefined
  return now ? { tab: now } : {}
}
