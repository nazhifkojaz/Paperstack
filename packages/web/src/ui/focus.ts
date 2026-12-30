/** For when a button takes itself away, by deleting what it belongs to: gives the focus
 *  to the page, or someone with a keyboard starts over at its top. */
export function focusPage() {
  const main = document.getElementById('main')
  main?.setAttribute('tabindex', '-1')
  main?.focus({ preventScroll: true })
}

/** The same for one item of a list. Call it before the item goes: the next one, or
 *  the one before it, gets the focus. */
export function focusNeighbour(item: HTMLElement | null, items: string) {
  const all = [...document.querySelectorAll<HTMLElement>(items)]
  const at = all.findIndex((other) => item?.contains(other))
  const next = all[at + 1] ?? all[at - 1]
  if (next) next.focus()
  else focusPage()
}
