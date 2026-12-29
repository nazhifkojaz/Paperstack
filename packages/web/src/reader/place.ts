import { useQueryClient } from '@tanstack/react-query'
import { type Paper, savePlace } from 'api-client'
import { useEffect, useEffectEvent } from 'react'
import { ask } from '@/api'
import type { PaperView } from '@/reader/pdf/PaperView'
import { paperRoute } from '@/router'

const PAUSE_MS = 1500

/** Remembers the page, in the address and in the library, once someone stays on it
 *  for a moment. */
export function useKeepPlace({ id, last_page: last }: Paper, view: PaperView) {
  const queryClient = useQueryClient()
  const navigate = paperRoute.useNavigate()

  const save = useEffectEvent(async (page: number) => {
    // It has to arrive even when the page is being closed.
    const saving = savePlace({ path: { paper_id: id }, body: { page }, keepalive: true })
    await ask(saving).catch(() => undefined)
    await queryClient.invalidateQueries({ queryKey: ['papers'] })
  })
  const showInAddress = useEffectEvent((page: number) =>
    navigate({ search: (search) => ({ ...search, page }), replace: true }),
  )
  const lastSaved = useEffectEvent(() => last)

  useEffect(() => {
    let seen = view.state.page
    let saved = lastSaved()
    let timer = setTimeout(keep, PAUSE_MS)
    const stop = view.subscribe(() => {
      if (view.state.page === seen) return
      seen = view.state.page
      clearTimeout(timer)
      timer = setTimeout(keep, PAUSE_MS)
    })
    window.addEventListener('pagehide', saveNow)
    return () => {
      stop()
      window.removeEventListener('pagehide', saveNow)
      saveNow()
    }

    function saveNow() {
      clearTimeout(timer)
      if (seen !== saved) void save(seen)
      saved = seen
    }
    function keep() {
      saveNow()
      void showInAddress(seen)
    }
  }, [view])
}
