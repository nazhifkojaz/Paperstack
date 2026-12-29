export const TABS = ['notes', 'chat', 'summary', 'citation'] as const

export type Tab = (typeof TABS)[number]
export type Panel = Tab | 'none'

/** What the address of a paper can say. */
export type ReaderSearch = { page?: number; panel?: Panel }

export function readReaderSearch({ page, panel }: Record<string, unknown>): ReaderSearch {
  const known = [...TABS, 'none' as const].find((name) => name === panel)
  return {
    ...(typeof page === 'number' && Number.isInteger(page) && page > 0 && { page }),
    ...(known && { panel: known }),
  }
}
