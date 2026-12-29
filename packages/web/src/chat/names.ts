import type { Paper } from 'api-client'
import type { FindPaper } from '@/chat/citations'

/** Finds papers by the names that models give them: the start of a title, a few
 *  words of it, its initials, or its first author. `sources` are the papers that the
 *  answer is based on, which decide when several fit. If that doesn't settle it, the
 *  name isn't found: a wrong link is worse than none. */
export function paperFinder(papers: Paper[], sources: ReadonlySet<string>): FindPaper {
  const known = papers.map((paper) => ({
    ...paper,
    label: labelOf(paper),
    words: wordsOf(paper.title),
  }))
  return (name) => {
    const words = wordsOf(name)
    if (words.length === 0) return undefined
    const fits = [
      ({ key }: Paper) => key === name.trim().toLowerCase(),
      ({ words: title }: { words: string[] }) => words.every((word, at) => title[at] === word),
      ({ words: title }: { words: string[] }) =>
        words.every((word) => title.some((other) => other.startsWith(word))) ||
        (words.length === 1 && initialsOf(title).includes(words[0] ?? '')),
      ({ authors, year }: Paper) => {
        const [author = ''] = wordsOf(authors[0] ?? '').slice(-1)
        const rest = words.filter((word) => !['et', 'al', author, String(year)].includes(word))
        return words.includes(author) && rest.length === 0
      },
    ]
    for (const fit of fits) {
      const found = known.filter(fit)
      const used = found.filter(({ id }) => sources.has(id))
      const [only, ...others] = used.length > 0 ? used : found
      if (only) return others.length === 0 ? only : undefined
    }
    return undefined
  }
}

/** What to call a paper where there is only room for a word or two. */
export function labelOf({ key, title }: Pick<Paper, 'key' | 'title'>): string {
  if (key) return key
  return title.length > 24 ? `${title.slice(0, 22).trimEnd()}…` : title
}

function wordsOf(text: string): string[] {
  const plain = text.normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase()
  return plain.match(/[\p{L}\p{N}]+/gu) ?? []
}

const SMALL = new Set([
  'a',
  'an',
  'and',
  'by',
  'for',
  'from',
  'in',
  'is',
  'of',
  'on',
  'the',
  'to',
  'with',
])

/** "rag" for the start of "Retrieval-Augmented Generation for…", in every length. */
function initialsOf(title: string[]): string[] {
  const letters = title.filter((word) => !SMALL.has(word)).map(([first]) => first)
  return letters.flatMap((_, at) => (at < 2 ? [] : letters.slice(0, at + 1).join('')))
}
