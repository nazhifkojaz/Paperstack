import type { Box } from 'api-client'
import type { PageText } from '@/reader/pdf/pageText'

/** Boxes are fractions of a page before it is turned, from its top left. On the
 *  screen it may be turned, by the file itself or by the reader. */
export function turnBox({ x, y, w, h }: Box, degrees: number): Box {
  switch (((degrees % 360) + 360) % 360) {
    case 90:
      return { x: 1 - y - h, y: x, w: h, h: w }
    case 180:
      return { x: 1 - x - w, y: 1 - y - h, w, h }
    case 270:
      return { x: y, y: 1 - x - w, w: h, h: w }
    default:
      return { x, y, w, h }
  }
}

export type PageSize = { width: number; height: number }

const byLength = (text: string) => text.length

/** Where on the page a part of its text is, one box for each line. The file only says
 *  how wide a whole piece of text is, so `widthOf` tells how much of it a part takes. */
export function boxesOfText(
  page: PageText,
  start: number,
  end: number,
  size: PageSize,
  widthOf: (text: string, font?: string) => number = byLength,
): Box[] {
  if (size.width <= 0 || size.height <= 0) return []
  const boxes: Box[] = []
  for (const { item, start: from, end: to } of page.items) {
    if (from >= end || to <= start) continue
    const { str } = item
    const first = Math.max(start - from, str.length - str.trimStart().length)
    const last = Math.min(end - from, str.trimEnd().length)
    const [a = 0, b = 0, c = 0, d = 0, left = 0, baseline = 0] = item.transform
    const across = Math.hypot(a, b)
    const up = Math.hypot(c, d)
    if (first >= last || across === 0 || up === 0) continue

    const upTo = (letter: number) =>
      (widthOf(str.slice(0, letter), item.font) / widthOf(str, item.font)) * item.width
    const width = upTo(last) - upTo(first)
    const height = item.height || up
    if (!(width > 0)) continue
    boxes.push({
      x: (left + upTo(first) * (a / across)) / size.width,
      y: (size.height - baseline - height) / size.height,
      w: width / size.width,
      h: height / size.height,
    })
  }
  return joinOnLine(boxes)
}

const CLOSE = 0.0001

function joinOnLine(boxes: Box[]): Box[] {
  const sorted = boxes.toSorted((one, two) =>
    Math.abs(one.y - two.y) > CLOSE ? one.y - two.y : one.x - two.x,
  )
  const joined: Box[] = []
  for (const box of sorted) {
    const last = joined.at(-1)
    if (
      last &&
      Math.abs(box.y - last.y) < CLOSE &&
      Math.abs(box.h - last.h) < CLOSE &&
      box.x <= last.x + last.w + Math.max(0.005, last.h * 4)
    ) {
      last.w = Math.max(last.x + last.w, box.x + box.w) - last.x
    } else {
      joined.push({ ...box })
    }
  }
  return joined
}

type Edges = { left: number; top: number; right: number; bottom: number }

/** Many small rectangles on the screen, as one for each line of text. Two columns
 *  next to each other stay apart. */
export function joinLines(rects: Edges[]): Edges[] {
  const visible = rects.filter(({ left, top, right, bottom }) => right > left && bottom > top)
  const heights = visible.map(({ top, bottom }) => bottom - top).sort((one, two) => one - two)
  const usual = heights[Math.floor((heights.length - 1) / 2)]
  if (usual === undefined) return []

  const lines: { top: number; bottom: number; parts: Edges[] }[] = []
  for (const rect of visible.toSorted((one, two) => one.top - two.top || one.left - two.left)) {
    if (rect.bottom - rect.top > usual * 2.5) continue
    const line = lines.find(({ top, bottom }) => {
      const shared = Math.min(bottom, rect.bottom) - Math.max(top, rect.top)
      return (
        shared >= Math.min(bottom - top, rect.bottom - rect.top) * 0.6 ||
        Math.abs((top + bottom) / 2 - (rect.top + rect.bottom) / 2) <= usual * 0.4
      )
    })
    if (line) {
      line.top = Math.min(line.top, rect.top)
      line.bottom = Math.max(line.bottom, rect.bottom)
      line.parts.push(rect)
    } else {
      lines.push({ top: rect.top, bottom: rect.bottom, parts: [rect] })
    }
  }

  const gap = Math.max(1, usual * 0.25)
  return lines.flatMap(({ top, bottom, parts }) => {
    const joined: Edges[] = []
    for (const { left, right } of parts.toSorted((one, two) => one.left - two.left)) {
      const last = joined.at(-1)
      if (last && left <= last.right + gap) last.right = Math.max(last.right, right)
      else joined.push({ left, right, top, bottom })
    }
    return joined
  })
}

/** A rectangle on the screen as a box on its page. */
export function boxOnPage(rect: Edges, page: Edges, degrees: number): Box {
  const x = part(rect.left, page.left, page.right)
  const y = part(rect.top, page.top, page.bottom)
  const w = part(rect.right, page.left, page.right) - x
  const h = part(rect.bottom, page.top, page.bottom) - y
  return turnBox({ x, y, w, h }, -degrees)
}

function part(value: number, from: number, to: number): number {
  return Math.min(1, Math.max(0, (value - from) / (to - from)))
}

export function isInside({ x, y, w, h }: Box, point: { x: number; y: number }): boolean {
  return point.x >= x && point.x <= x + w && point.y >= y && point.y <= y + h
}
