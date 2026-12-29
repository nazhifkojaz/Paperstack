/** A place in the paper that an answer refers to, and what it says about it. */
export type Citation = { first: number; last: number; claim: string }

type Node = {
  type: string
  value?: string
  url?: string
  children?: Node[]
  data?: { hProperties: Record<string, string | number> }
}

// [p.6], [p. 6], [pp. 6-7], [p.6, p.9] and, in old answers, [Page 3 · Methods].
const CITED = /\[((?:pp?\.|pages?)\s*\d[^\][]{0,80})\]/gi
const PAGES = /(\d+)(?:\s*[-–]\s*(?:pp?\.\s*)?(\d+))?/g

/** A plugin for the Markdown parser that turns the pages an answer cites into
 *  links. Each one carries the sentence before it, to find what it is about. */
export function markCitations() {
  return (tree: Node) => visit(tree, { text: '' })
}

const BLOCKS = new Set(['paragraph', 'heading', 'tableCell'])

function visit(node: Node, before: { text: string }) {
  if (!node.children || node.type === 'link') return
  node.children = node.children.flatMap((child) => {
    if (child.type === 'text') return split(child.value ?? '', before)
    if (child.value) before.text += child.value
    visit(child, BLOCKS.has(child.type) ? { text: '' } : before)
    return child
  })
}

function split(text: string, before: { text: string }): Node[] {
  const nodes: Node[] = []
  const add = (value: string) => {
    if (!value) return
    nodes.push({ type: 'text', value })
    before.text += value
  }
  let end = 0
  for (const match of text.matchAll(CITED)) {
    add(text.slice(end, match.index))
    end = match.index + match[0].length
    const claim = lastSentence(before.text)
    const [pages = ''] = (match[1] ?? '').split('·')
    for (const [, first, last] of pages.matchAll(PAGES)) {
      if (first) nodes.push(link({ first: Number(first), last: Number(last ?? first), claim }))
    }
  }
  add(text.slice(end))
  return nodes
}

function link({ first, last, claim }: Citation): Node {
  return {
    type: 'link',
    url: '#',
    data: { hProperties: { 'data-first': first, 'data-last': last, 'data-claim': claim } },
    children: [{ type: 'text', value: pageLabel(first, last) }],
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
