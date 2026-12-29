import { joinSplitWords, type PageText, simplify } from '@/reader/pdf/pageText'

/** A part of a page's text, and how sure we are that it is the right one. */
export type Found = { start: number; end: number; score: number }

/** The least that still counts as word for word. */
export const LITERAL = 0.9

/** Finds a quote in a page's text. What a model quotes isn't always word for word,
 *  so this ends with the most similar passage. */
export function findQuote(page: PageText, quote: string): Found | null {
  if (!quote.trim() || !page.text) return null

  const exact = page.text.indexOf(quote)
  if (exact >= 0) return { start: exact, end: exact + quote.length, score: 1 }

  const wanted = simplify(quote).plain
  return (
    fromPlain(page, literal(page.plain, wanted), 0.95) ??
    withSplitWords(page, wanted) ??
    fromPlain(page, withoutOuterWords(page.plain, wanted), 0.7) ??
    fromPlain(page, similarLetters(page.plain, wanted), 0.55) ??
    fromPlain(page, similarWords(page.plain, wanted), 0.5)
  )
}

type Span = [start: number, end: number]

function fromPlain(page: PageText, span: Span | null, score: number): Found | null {
  if (!span) return null
  const start = page.toText[span[0]] ?? 0
  const end = page.toText[span[1]] ?? page.text.length
  return end > start ? { start, end, score } : null
}

function literal(text: string, wanted: string): Span | null {
  const start = wanted ? text.indexOf(wanted) : -1
  return start < 0 ? null : [start, start + wanted.length]
}

function withSplitWords(page: PageText, wanted: string): Found | null {
  const { joined, toPlain } = joinSplitWords(page.plain)
  const span = literal(joined, wanted)
  if (!span) return null
  const first = toPlain[span[0]] ?? 0
  const last = toPlain[span[1] - 1] ?? page.plain.length
  return fromPlain(page, [first, last + 1], LITERAL)
}

/** The first and last word are the likeliest to be cut or changed. */
function withoutOuterWords(text: string, wanted: string): Span | null {
  const words = wanted.split(/\s+/).filter(Boolean)
  return words.length < 3 ? null : literal(text, words.slice(1, -1).join(' '))
}

/** The longest sequence of letters that both have in the same order. */
function similarLetters(text: string, wanted: string, least = 0.65): Span | null {
  const height = text.length
  const width = wanted.length
  if (width < 4 || height === 0) return null

  const row = width + 1
  const lengths = new Uint16Array((height + 1) * row)
  const at = (index: number) => lengths[index] ?? 0
  for (let i = 1; i <= height; i++) {
    const letter = text.charCodeAt(i - 1)
    for (let j = 1; j <= width; j++) {
      const here = i * row + j
      lengths[here] =
        letter === wanted.charCodeAt(j - 1)
          ? at(here - row - 1) + 1
          : Math.max(at(here - row), at(here - 1))
    }
  }
  if (at(height * row + width) / width < least) return null

  let first = height
  let last = -1
  let i = height
  let j = width
  while (i > 0 && j > 0) {
    const here = i * row + j
    if (text[i - 1] === wanted[j - 1]) {
      first = i - 1
      last = Math.max(last, i - 1)
      i -= 1
      j -= 1
    } else if (at(here - row) >= at(here - 1)) i -= 1
    else j -= 1
  }
  const length = last - first + 1
  return length > width * 2.5 || length < width * 0.4 ? null : [first, last + 1]
}

/** Most of the words in the same order, with others in between. */
function similarWords(text: string, wanted: string, least = 0.6): Span | null {
  const there = wordsOf(text)
  const sought = wordsOf(wanted)
  if (sought.length < 2) return null

  let next = 0
  const matches: { start: number; end: number }[] = []
  for (const { word } of sought) {
    const index = there.findIndex((other, place) => place >= next && other.word === word)
    const match = there[index]
    if (!match) continue
    matches.push(match)
    next = index + 1
  }
  const first = matches[0]
  const last = matches.at(-1)
  if (!first || !last || matches.length < Math.ceil(sought.length * least)) return null
  const length = last.end - first.start
  const isAlike = length <= wanted.length * 2 && length >= wanted.length * 0.5
  return isAlike ? [first.start, last.end] : null
}

function wordsOf(text: string) {
  return [...text.matchAll(/[a-z0-9]+(?:['-][a-z0-9]+)*/g)].map((match) => ({
    word: match[0],
    start: match.index,
    end: match.index + match[0].length,
  }))
}
