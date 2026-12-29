const PANELS = ['notes', 'none'] as const

export type Panel = (typeof PANELS)[number]

/** What the address of a paper can say. */
export type ReaderSearch = { page?: number; panel?: Panel }

export function readReaderSearch({ page, panel }: Record<string, unknown>): ReaderSearch {
  const known = PANELS.find((name) => name === panel)
  return {
    ...(typeof page === 'number' && Number.isInteger(page) && page > 0 && { page }),
    ...(known && { panel: known }),
  }
}
