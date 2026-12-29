/** How far back the numbers go. The week is left out of the address. */
export type WindowSearch = { days?: 30 | 90 }

export function readWindow(search: Record<string, unknown>): WindowSearch {
  return search.days === 30 || search.days === 90 ? { days: search.days } : {}
}

/** Long lists come in pages. The first one is left out of the address. */
export type PageSearch = { page?: number }

export function readPage(search: Record<string, unknown>): PageSearch {
  const { page } = search
  return Number.isInteger(page) && Number(page) > 1 ? { page: Number(page) } : {}
}

export type PeopleSearch = PageSearch & { q?: string }

export function readPeople(search: Record<string, unknown>): PeopleSearch {
  // The router reads a number as a number.
  const q =
    typeof search.q === 'string' || typeof search.q === 'number'
      ? String(search.q).slice(0, 255)
      : ''
  return { ...(q && { q }), ...readPage(search) }
}
