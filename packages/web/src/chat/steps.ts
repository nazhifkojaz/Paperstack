import type { Step } from '@/chat/events'

/** What the assistant did, in one line and in full. */
export function describeSteps(steps: Step[]): { summary: string; lines: string[] } {
  const calls = steps.filter(({ kind }) => kind === 'tool_call')
  const searches = calls.filter(({ tool }) => tool?.startsWith('search_')).length
  const pages = calls.filter(({ tool }) => tool === 'read_pages').flatMap(pagesOf)
  const parts = [
    searches > 0 && `searched ${times(searches)}`,
    pages.length > 0 && `read ${pageList(pages)}`,
    calls.some(({ tool }) => tool === 'get_paper_metadata') && 'looked up the details',
    calls.some(({ tool }) => tool === 'list_collection_papers') && 'listed the papers',
  ].filter((part) => part !== false)

  return {
    summary: capitalized(parts.join(', ')),
    lines: calls.map((call) => capitalized(describe(call).done)),
  }
}

/** What is going on right now. */
export function currentStep(steps: Step[]): string {
  const last = steps.at(-1)
  return last?.kind === 'tool_call' ? capitalized(describe(last).doing) : 'Thinking'
}

function describe(call: Step): { doing: string; done: string } {
  const query = call.args?.['query']
  const words = typeof query === 'string' && query ? ` for “${query}”` : ''
  switch (call.tool) {
    case 'search_paper':
    case 'search_collection':
      return { doing: `searching${words}`, done: `searched${words}` }
    case 'read_pages': {
      const pages = pageList(pagesOf(call))
      return { doing: `reading ${pages}`, done: `read ${pages}` }
    }
    case 'get_paper_metadata':
      return { doing: 'looking up the details', done: 'looked up the details' }
    case 'list_collection_papers':
      return { doing: 'listing the papers', done: 'listed the papers' }
    default:
      return { doing: 'working', done: 'used a tool' }
  }
}

/** The pages a call asked for. A model wrote them, so they can be anything. */
function pagesOf({ args }: Step): number[] {
  const first = Number(args?.['page_start'])
  const last = Number(args?.['page_end'] ?? first)
  if (!Number.isInteger(first) || first < 1) return []
  const count = Math.min(Math.max(last - first + 1 || 1, 1), 100)
  return Array.from({ length: count }, (_, index) => first + index)
}

/** "page 3", "pages 3 and 9" or "pages 3–5, 9 and 12". */
export function pageList(pages: number[]): string {
  const ranges: [first: number, last: number][] = []
  for (const page of [...new Set(pages)].sort((one, two) => one - two)) {
    const range = ranges.at(-1)
    if (range && page === range[1] + 1) range[1] = page
    else ranges.push([page, page])
  }
  const names = ranges.flatMap(([first, last]) => {
    if (first === last) return [String(first)]
    return last === first + 1 ? [String(first), String(last)] : [`${first}–${last}`]
  })
  if (names.length === 0) return 'some pages'
  const last = names.pop() ?? ''
  const isOne = names.length === 0 && !last.includes('–')
  return `${isOne ? 'page' : 'pages'} ${names.length > 0 ? `${names.join(', ')} and ` : ''}${last}`
}

function times(count: number): string {
  return count === 1 ? 'once' : count === 2 ? 'twice' : `${count} times`
}

function capitalized(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1)
}
