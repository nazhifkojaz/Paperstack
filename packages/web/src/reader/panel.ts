import { useSyncExternalStore } from 'react'
import type { Panel } from '@/reader/search'
import { paperRoute } from '@/router'

const WIDE = '(min-width: 64rem)'

function subscribe(listener: () => void) {
  const query = window.matchMedia(WIDE)
  query.addEventListener('change', listener)
  return () => query.removeEventListener('change', listener)
}

/** Whether a panel fits next to the paper. If not, it goes over it. */
export function useIsWide(): boolean {
  return useSyncExternalStore(subscribe, () => window.matchMedia(WIDE).matches)
}

/** The panel that is open. It's in the address, so a reload keeps it. */
export function usePanel(): [Panel, (panel: Panel) => void] {
  const { panel } = paperRoute.useSearch()
  const navigate = paperRoute.useNavigate()
  const isWide = useIsWide()
  return [
    panel ?? (isWide ? 'notes' : 'none'),
    (next) =>
      void navigate({ search: (search) => ({ ...search, panel: next }), replace: true }),
  ]
}
