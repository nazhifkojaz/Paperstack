/** A place that an answer refers to, and what it says about it. */
export type Citation = {
  first: number
  last: number
  claim: string
  /** Which paper, in an answer about several. */
  paperId?: string
}

/** Finds the paper that an answer calls by some short name. */
export type FindPaper = (name: string) => { id: string; label: string } | undefined

type Node = {
  type: string
  value?: string
  url?: string
  children?: Node[]
  data?: { hProperties: Record<string, string | number> }
}

// [p.6], [p. 6], [pp. 6-7], [p.6, p.9] and, in old answers, [Page 3 · Methods].
const CITED = /\[((?:pp?\.|pages?)\s*\d[^\][]{0,80})\]/gi
// [Attention, p.4], [Attention, p.4; BERT, pp. 2-3] and [lewis2020, p. 6, p. 9].
const CITED_BY_NAME = /\[([^\][]{1,200}\d)\]/g
const NAMED = /^(.{1,120}?)[,:]?\s+((?:pp?\.|pages?)\s*\d.*)$/i
const PAGES = /(\d+)(?:\s*[-–]\s*(?:pp?\.\s*)?(\d+))?/g

/** A plugin for the Markdown parser that turns the pages an answer cites into
 *  links. Each one carries the sentence before it, to find what it is about.
 *  With `find`, the answer is about several papers, and names them. */
export function markCitations(find?: FindPaper) {
  return (tree: Node) => visit(tree, { text: '' }, find)
}

const BLOCKS = new Set(['paragraph', 'heading', 'tableCell'])

function visit(node: Node, before: { text: string }, find?: FindPaper) {
  if (!node.children || node.type === 'link') return
  node.children = node.children.flatMap((child) => {
    if (child.type === 'text') return split(child.value ?? '', before, find)
    if (child.value) before.text += child.value
    visit(child, BLOCKS.has(child.type) ? { text: '' } : before, find)
    return child
  })
}

function split(text: string, before: { text: string }, find?: FindPaper): Node[] {
  const nodes: Node[] = []
  const add = (value: string) => {
    if (!value) return
    nodes.push({ type: 'text', value })
    before.text += value
  }
  let end = 0
  for (const match of text.matchAll(find ? CITED_BY_NAME : CITED)) {
    const places = find ? named(match[1] ?? '', find) : [{ pages: match[1] ?? '' }]
    if (!places) continue // these are other words in brackets
    add(text.slice(end, match.index))
    end = match.index + match[0].length
    const claim = lastSentence(before.text)
    const links: Node[] = []
    for (const { pages, paper } of places) {
      for (const [, first, last] of (pages.split('·')[0] ?? '').matchAll(PAGES)) {
        if (!first) continue
        const place = { first: Number(first), last: Number(last ?? first), claim }
        if (links.length > 0) links.push({ type: 'text', value: ' ' })
        links.push(link(place, paper))
      }
    }
    nodes.push(...links)
  }
  add(text.slice(end))
  return nodes
}

type Place = { pages: string; paper?: { id: string; label: string } }

/** The papers in brackets, or null if we don't know every one of them. */
function named(text: string, find: FindPaper): Place[] | null {
  const places: Place[] = []
  for (const part of text.split(';')) {
    const [, name, pages] = NAMED.exec(part.trim()) ?? []
    const paper = name && find(name)
    if (!paper || !pages) return null
    places.push({ pages, paper })
  }
  return places
}

function link({ first, last, claim }: Citation, paper?: Place['paper']): Node {
  const pages = pageLabel(first, last)
  const place = { 'data-first': first, 'data-last': last, 'data-claim': claim }
  return {
    type: 'link',
    url: '#',
    data: { hProperties: { ...place, ...(paper && { 'data-paper': paper.id }) } },
    children: [{ type: 'text', value: paper ? `${paper.label}, ${pages}` : pages }],
  }
}

export function pageLabel(first: number, last: number): string {
  return last > first ? `pp. ${first}–${last}` : `p. ${first}`
}

/** Without the end of a sentence that is only a few words, such as "Table 2." */
function lastSentence(text: string): string {
  const sentences = text.trim().split(/(?<=[.!?])\s+/)
  let last = sentences.pop() ?? ''
  while (last.split(/\s+/).length < 5 && sentences.length > 0) {
    last = `${sentences.pop() ?? ''} ${last}`
  }
  return last
}
