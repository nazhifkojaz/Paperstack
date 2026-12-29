import type { ListPapersData } from 'api-client'

type Query = NonNullable<ListPapersData['query']>
export type Show = NonNullable<Query['show']>
export type Sort = NonNullable<Query['sort']>

/** What the library shows. It lives in the address, so it can be bookmarked and
 *  the back button works. What is left out has its usual value. */
export type LibrarySearch = {
  show?: Exclude<Show, 'all'>
  collection?: string
  q?: string
  sort?: Exclude<Sort, 'added'>
  reverse?: true
  view?: 'list'
}

const SHOW = ['reading', 'unread', 'highlighted', 'attention', 'unfiled'] as const
const SORT = ['read', 'year', 'title'] as const
const ID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i

/** Anyone can type an address, so only what makes sense gets through. */
export function readLibrarySearch(search: Record<string, unknown>): LibrarySearch {
  const show = SHOW.find((value) => value === search.show)
  const sort = SORT.find((value) => value === search.sort)
  const collection =
    typeof search.collection === 'string' && ID.test(search.collection)
      ? search.collection
      : undefined
  // The router reads 2017 as a number.
  const q =
    typeof search.q === 'string' || typeof search.q === 'number'
      ? String(search.q).slice(0, 300)
      : undefined
  return {
    ...(show && { show }),
    ...(collection && { collection }),
    ...(q && { q }),
    ...(sort && { sort }),
    ...(search.reverse === true && { reverse: true }),
    ...(search.view === 'list' && { view: 'list' }),
  }
}
