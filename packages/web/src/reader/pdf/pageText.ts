/** A page's text as one string, and where on the page each part of it is. Taken
 *  over from the first version of Paperstack, so that highlights land where they
 *  did there. */

/** A piece of text as pdf.js reads it from the file. */
export type TextItem = {
  str: string
  width: number
  height: number
  /** A font like the one it is written in, as CSS names it. */
  font?: string | undefined
  /** Font size, slant and place, in PDF units from the bottom left. */
  transform: number[]
}

export type PageText = {
  items: { item: TextItem; start: number; end: number }[]
  text: string
  /** The text in small letters, with simple quotes, dashes and spaces. */
  plain: string
  /** For each character of `plain`, its place in `text`. */
  toText: number[]
}

export function readPageText(items: TextItem[]): PageText {
  let text = ''
  const placed: PageText['items'] = []
  for (const item of items) {
    // Pieces are often words, with nothing in the file to say there is a space.
    if (placed.length > 0 && !/\s$/.test(text) && !/^\s/.test(item.str)) text += ' '
    const start = text.length
    text += item.str
    placed.push({ item, start, end: text.length })
  }
  const { plain, toText } = simplify(text)
  return { items: placed, text, plain, toText }
}

const SIMPLE: Record<string, string> = {
  '\u2018': "'",
  '\u2019': "'",
  '\u201c': '"',
  '\u201d': '"',
  '\u2013': '-',
  '\u2014': '-',
}
const INVISIBLE = /^[\u00ad\u200b\ufeff\u200c\u200d]$/
const BULLET = /^[•\u25e6\u25aa\u25b8\u25ba\u2023\u2043\u2219\u00b7]$/

/** The same words are written in many ways. This leaves one. */
export function simplify(text: string): { plain: string; toText: number[] } {
  let plain = ''
  const toText: number[] = []
  let at = 0
  for (const character of text) {
    const place = at
    at += character.length
    // This also takes letters apart that are printed as one, such as "fi".
    let simple = character.normalize('NFKC')
    if (INVISIBLE.test(simple)) continue
    if (BULLET.test(simple)) simple = '*'
    else if (/^\s+$/.test(simple)) simple = ' '
    simple = (SIMPLE[simple] ?? simple).toLowerCase()
    if (simple === ' ' && plain.endsWith(' ')) continue
    plain += simple
    for (let index = 0; index < simple.length; index++) toText.push(place)
  }
  return { plain, toText }
}

/** Puts words together again that were split at the end of a line. */
export function joinSplitWords(plain: string): { joined: string; toPlain: number[] } {
  let joined = ''
  const toPlain: number[] = []
  let at = 0
  while (at < plain.length) {
    if (plain[at] === '-' && /\w/.test(plain[at - 1] ?? '')) {
      const rest = /^-\s+(?=\w)/.exec(plain.slice(at, at + 8))
      if (rest) {
        at += rest[0].length
        continue
      }
    }
    joined += plain.charAt(at)
    toPlain.push(at)
    at += 1
  }
  return { joined, toPlain }
}
