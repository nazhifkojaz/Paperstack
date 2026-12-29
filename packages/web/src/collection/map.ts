import type { Line, Paper } from 'api-client'

export const CARD = { width: 200, height: 76 }
const MARGIN = 20
const TOP = 48 // for the years
const ROW = CARD.height + 30
const COLUMN = CARD.width + 52
const GAP = 88 // for years without papers
const MOST_ROWS = 6
const FEWEST_ROWS = 4

export type Spot = { x: number; y: number }

export type Drawing = {
  width: number
  height: number
  /** A year, or a span of years with no papers in it. */
  years: { label: string; x: number; isEmpty: boolean }[]
  spots: ReadonlyMap<string, Spot>
}

/** Puts papers in columns by year, from left to right. Within a year they are placed
 *  near the older ones they are connected to, so that fewer lines cross. */
export function drawMap(papers: Paper[], lines: Line[]): Drawing {
  const byYear = Map.groupBy(papers, ({ year }) => year)
  const order = [...byYear.keys()].sort((a, b) => (a ?? Infinity) - (b ?? Infinity))
  const most = Math.max(0, ...[...byYear.values()].map(({ length }) => length))
  const rows = Math.min(MOST_ROWS, Math.max(FEWEST_ROWS, most))
  const space = rows * ROW

  const near = neighbours(lines)
  const spots = new Map<string, Spot>()
  const years: Drawing['years'] = []
  let x = MARGIN
  let column = 0
  let before: number | null = null
  for (const year of order) {
    if (before !== null && year !== null && year - before > 1) {
      const label = year - before === 2 ? `${before + 1}` : `${before + 1}–${year - 1}`
      years.push({ label, x, isEmpty: true })
      x += GAP
    }
    before = year
    years.push({ label: year === null ? 'No year' : String(year), x, isEmpty: false })

    const height = ({ id }: Paper) => {
      const placed = (near.get(id) ?? []).flatMap((other) => spots.get(other)?.y ?? [])
      const sum = placed.reduce((total, y) => total + y, 0)
      return placed.length > 0 ? sum / placed.length : space / 2
    }
    const group = (byYear.get(year) ?? [])
      .map((paper) => ({ paper, wanted: height(paper) }))
      .sort((a, b) => a.wanted - b.wanted)
    const columns = Math.ceil(group.length / rows)
    for (let part = 0; part < columns; part++) {
      const stack = group.filter((_, at) => at % columns === part)
      const step = space / stack.length
      // Next to each other at the same height, a line would run behind the cards.
      const shift = (column % 2 === 0 ? -1 : 1) * 11
      stack.forEach(({ paper }, at) => {
        spots.set(paper.id, { x, y: TOP + step * (at + 0.5) - CARD.height / 2 + shift })
      })
      x += COLUMN
      column++
    }
  }
  return { width: x - (COLUMN - CARD.width) + MARGIN, height: TOP + space + 10, years, spots }
}

function neighbours(lines: Line[]): ReadonlyMap<string, string[]> {
  const near = new Map<string, string[]>()
  for (const { source, target } of lines) {
    near.set(source, [...(near.get(source) ?? []), target])
    near.set(target, [...(near.get(target) ?? []), source])
  }
  return near
}

/** The way from one card to another. The cards cover its ends. */
export function pathBetween(from: Spot, to: Spot): string {
  const [x1, y1, x2, y2] = [
    from.x + CARD.width / 2,
    from.y + CARD.height / 2,
    to.x + CARD.width / 2,
    to.y + CARD.height / 2,
  ].map(Math.round) as [number, number, number, number]
  const middle = Math.round((x1 + x2) / 2)
  if (Math.abs(x2 - x1) < COLUMN / 2) {
    const side = x1 + CARD.width / 2 + 50
    return `M ${x1} ${y1} C ${side} ${y1} ${side} ${y2} ${x2} ${y2}`
  }
  return `M ${x1} ${y1} C ${middle} ${y1} ${middle} ${y2} ${x2} ${y2}`
}
