import type { Piece } from 'api-client'

// Not after "et al." and the like, or inside a number.
const END = /(?<=[.!?]["”’)]?)(?<!\b(?:al|vs|e\.g|i\.e|Fig|Eq)\.)\s+/u

/** Cuts a text with papers in it into sentences, without the spaces between them. */
export function asSentences(pieces: Piece[]): Piece[][] {
  const sentences: Piece[][] = [[]]
  for (const piece of pieces) {
    if (piece.paper_id) {
      sentences.at(-1)?.push(piece)
      continue
    }
    const [rest = '', ...next] = (piece.text ?? '').split(END)
    if (rest) sentences.at(-1)?.push({ text: rest })
    for (const text of next) sentences.push(text ? [{ text }] : [])
  }
  return sentences.filter((sentence) => sentence.length > 0)
}

export function papersIn(pieces: Piece[]): Set<string> {
  return new Set(pieces.flatMap(({ paper_id }) => paper_id ?? []))
}
