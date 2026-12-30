import type { Panel } from '@/reader/search'
import { paperRoute } from '@/router'
import { useIsWide } from '@/ui/screen'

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
