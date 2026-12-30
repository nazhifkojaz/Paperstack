import { useSyncExternalStore } from 'react'

const subscribeTo = (query: string) => (listener: () => void) => {
  const list = window.matchMedia(query)
  list.addEventListener('change', listener)
  return () => list.removeEventListener('change', listener)
}
const WIDE = '(min-width: 64rem)'
const VERY_WIDE = '(min-width: 80rem)'
const [onWide, onVeryWide] = [subscribeTo(WIDE), subscribeTo(VERY_WIDE)]

/** Whether a panel fits next to a page. If not, it goes over it. */
export function useIsWide(): boolean {
  return useSyncExternalStore(onWide, () => window.matchMedia(WIDE).matches)
}

/** Whether the outline of a paper fits as well. */
export function useIsVeryWide(): boolean {
  return useSyncExternalStore(onVeryWide, () => window.matchMedia(VERY_WIDE).matches)
}
