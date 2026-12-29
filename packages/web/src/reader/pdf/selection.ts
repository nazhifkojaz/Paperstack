import type { Box } from 'api-client'
import { joinLines } from '@/reader/pdf/boxes'
import type { PaperView } from '@/reader/pdf/PaperView'

const CONTEXT_LENGTH = 40

/** Selected text on one page. */
export type SelectedPart = {
  page: number
  boxes: Box[]
  text: string
  /** The words around it, to find it again should its place ever be lost. */
  before: string
  after: string
}

export type SelectedText = {
  parts: SelectedPart[]
  text: string
  /** Its first and last line, on the screen. */
  first: Line
  last: Line
}

type Line = { left: number; top: number; right: number; bottom: number }

/** What is selected in the paper, page by page. */
export function readSelection(view: PaperView): SelectedText | null {
  const selection = document.getSelection()
  if (!selection || selection.isCollapsed || selection.rangeCount === 0) return null
  const range = selection.getRangeAt(0)

  const parts: SelectedPart[] = []
  const lines: Line[] = []
  for (const { page, element } of view.textLayers()) {
    if (!range.intersectsNode(element)) continue
    const { text, before, after, rects } = readPart(element, range)
    const found = joinLines(rects)
    if (!text || found.length === 0) continue
    parts.push({
      page,
      text,
      before,
      after,
      boxes: found.map((line) => view.boxAt(page, line)),
    })
    lines.push(...found)
  }
  const [first] = lines
  const last = lines.at(-1)
  if (!first || !last) return null
  parts.sort((one, two) => one.page - two.page)
  return { parts, text: parts.map(({ text }) => text).join(' '), first, last }
}

function readPart(page: HTMLElement, range: Range) {
  let text = ''
  let before = ''
  let after = ''
  const rects: DOMRect[] = []
  const walker = document.createTreeWalker(page, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT)
  while (walker.nextNode()) {
    const node = walker.currentNode
    if (node instanceof HTMLBRElement) {
      if (after) after += '\n'
      else if (text) text += '\n'
      else before += '\n'
    }
    if (!(node instanceof Text)) continue

    const isIn = range.intersectsNode(node)
    const from = !isIn ? 0 : node === range.startContainer ? range.startOffset : 0
    const to = !isIn ? 0 : node === range.endContainer ? range.endOffset : node.length
    if (from < to) {
      before += node.data.slice(0, from)
      text += node.data.slice(from, to)
      after += node.data.slice(to)
      const piece = document.createRange()
      piece.setStart(node, from)
      piece.setEnd(node, to)
      rects.push(...piece.getClientRects())
    } else if (text) after += node.data
    else before += node.data
  }
  return {
    text: readable(text),
    before: readable(before).slice(-CONTEXT_LENGTH),
    after: readable(after).slice(0, CONTEXT_LENGTH),
    rects,
  }
}

/** Text from a PDF as someone would type it: without line breaks, words that were
 *  split at the end of a line, or letters that were printed as one. */
export function readable(text: string): string {
  return text
    .replace(/[\uFB00-\uFB06]/g, (letters) => letters.normalize('NFKC'))
    .replace(/([\p{L}\p{N}-]+)-\s*\n\s*(?=\p{Ll})/gu, (_, start: string) =>
      // "state-of-" and "the-art" belong together with the hyphen, "consid-" and
      // "ered" without it.
      start.includes('-') ? `${start}-` : start,
    )
    .replace(/\s+/g, ' ')
    .trim()
}
