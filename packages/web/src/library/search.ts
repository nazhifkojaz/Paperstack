import type { ListPapersData } from 'api-client'

type Query = NonNullable<ListPapersData['query']>
export type Show = NonNullable<Query['show']>
export type Sort = NonNullable<Query['sort']>

/** Which papers a list shows, and how. It lives in the address, so it can be
 *  bookmarked and the back button works. What is left out has its usual value. */
export type PaperSearch = {
  show?: Exclude<Show, 'all'>
  q?: string
  sort?: Exclude<Sort, 'added'>
  reverse?: true
  view?: 'list'
}

const SHOW = ['reading', 'unread', 'highlighted', 'attention', 'unfiled'] as const
const SORT = ['read', 'year', 'title'] as const

/** Anyone can type an address, so only what makes sense gets through. */
export function readPaperSearch(search: Record<string, unknown>): PaperSearch {
  const show = SHOW.find((value) => value === search.show)
  const sort = SORT.find((value) => value === search.sort)
  // The router reads 2017 as a number.
  const q =
    typeof search.q === 'string' || typeof search.q === 'number'
      ? String(search.q).slice(0, 300)
      : undefined
  return {
    ...(show && { show }),
    ...(q && { q }),
    ...(sort && { sort }),
    ...(search.reverse === true && { reverse: true }),
    ...(search.view === 'list' && { view: 'list' }),
  }
}

/** The part that stays when someone goes to other papers: how they are shown. */
export function lookOf({ view, sort, reverse }: PaperSearch): PaperSearch {
  return {
    ...(view && { view }),
    ...(sort && { sort }),
    ...(reverse && { reverse }),
  }
}
