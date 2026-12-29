import { useSyncExternalStore } from 'react'
import type { PaperView, ViewState } from '@/reader/pdf/PaperView'

/** A part of what is on the screen now. Draws the component again when it changes. */
export function useView<T>(view: PaperView, pick: (state: ViewState) => T): T {
  return useSyncExternalStore(view.subscribe, () => pick(view.state))
}
