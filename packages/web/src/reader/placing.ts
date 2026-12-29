import { type FoundPlace, type Highlight, saveHighlightPlaces } from 'api-client'
import { useEffect, useMemo, useState } from 'react'
import { ask } from '@/api'
import { inReadingOrder } from '@/reader/highlights'
import { findQuote, type Found, LITERAL } from '@/reader/pdf/findQuote'
import type { Pdf } from '@/reader/pdf/openPdf'

const CONTEXT_LENGTH = 40

type Places = ReadonlyMap<string, FoundPlace | null>

/** Automatic highlights are only a quote and a page. This finds where on the page
 *  each one is, and saves that. Returns all highlights with their places, and the ids
 *  of the ones that aren't there. */
export function usePlacing(paperId: string, pdf: Pdf, highlights: Highlight[]) {
  const [places, setPlaces] = useState<Places>(new Map())
  const next = highlights.filter(
    (highlight) => isUnplaced(highlight) && !places.has(highlight.id),
  )
  const nextIds = next.map(({ id }) => id).join()

  useEffect(() => {
    if (next.length === 0) return
    const leaving = new AbortController()
    void place()
    return () => leaving.abort()

    async function place() {
      const results: [string, FoundPlace | null][] = []
      for (const highlight of next) {
        const place = await findPlace(pdf, highlight)
        if (leaving.signal.aborted) return
        results.push([highlight.id, place && { id: highlight.id, ...place }])
      }
      setPlaces((before) => new Map([...before, ...results]))
      const found = results.flatMap(([, place]) => place ?? [])
      if (found.length === 0) return
      // If this fails, the next visit finds them again.
      const saving = ask(saveHighlightPlaces({ path: { paper_id: paperId }, body: found }))
      await saving.catch(() => undefined)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- nextIds stands for next
  }, [nextIds, pdf, paperId])

  return useMemo(() => {
    const lost = new Set<string>()
    const placed = highlights.map((highlight) => {
      const place = isUnplaced(highlight) ? places.get(highlight.id) : undefined
      if (place === null) lost.add(highlight.id)
      return place ? { ...highlight, page: place.page, boxes: place.boxes } : highlight
    })
    return { placed: placed.toSorted(inReadingOrder), lost }
  }, [highlights, places])
}

const isUnplaced = ({ kind, boxes, text }: Highlight) =>
  kind === 'text' && boxes.length === 0 && text !== null

/** On its own page or, because models miscount, one or two pages away. */
export async function findPlace(
  pdf: Pick<Pdf, 'pageCount' | 'textOf' | 'boxesOf'>,
  { page, text }: Pick<Highlight, 'page' | 'text'>,
): Promise<Omit<FoundPlace, 'id'> | null> {
  let best: (Found & { page: number }) | null = null
  for (const near of [page, page - 1, page + 1, page - 2, page + 2]) {
    if (near < 1 || near > pdf.pageCount) continue
    const found = findQuote(await pdf.textOf(near), text ?? '')
    if (found && found.score > (best?.score ?? 0)) best = { ...found, page: near }
    if (best && best.score >= LITERAL) break
    // Comparing every letter takes a moment. Let the page scroll in between.
    await new Promise((resolve) => setTimeout(resolve))
  }
  if (!best) return null
  const boxes = await pdf.boxesOf(best.page, best.start, best.end)
  if (boxes.length === 0) return null
  const { text: all } = await pdf.textOf(best.page)
  return {
    page: best.page,
    boxes,
    before: all.slice(Math.max(0, best.start - CONTEXT_LENGTH), best.start),
    after: all.slice(best.end, best.end + CONTEXT_LENGTH),
  }
}
