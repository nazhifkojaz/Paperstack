import type { Box } from 'api-client'
import type { Citation } from '@/chat/citations'
import type { Pdf } from '@/reader/pdf/openPdf'

/** Too common to say what a sentence is about. */
const COMMON = new Set(
  'about also been between both does each from have into more most only other over same some such than that their them then there these they this those through used using very well were when where which while with would'.split(
    ' ',
  ),
)
/** Up to a full stop that ends it, unlike those in "et al.", "Fig. 3" and "28 . 4",
 *  which is how numbers in a formula come out. */
const SENTENCE =
  /\S.*?(?:(?:[!?]|(?<!\b(?:al|vs|[Ff]igs?|[Ee]qs?|[Ss]ecs?|[Tt]ab))(?:(?<!\d ?)\.|\.(?! *\d)))(?=\s+[^\p{Ll}\s])|$)/gsu
/** How many words two sentences must share at least. A number counts for two. */
const LEAST = 3

export type Evidence = { page: number; boxes: Box[] }

/** The passage that an answer is most likely about. Models only name the page, so
 *  this looks there for the sentence that shares the most words with theirs. */
export async function findEvidence(
  pdf: Pick<Pdf, 'pageCount' | 'textOf' | 'boxesOf'>,
  { first, last, claim }: Citation,
): Promise<Evidence | null> {
  const wanted = wordsOf(claim)
  let best = { score: 0, page: 0, start: 0, end: 0 }
  for (let page = first; page <= Math.min(last, first + 4, pdf.pageCount); page++) {
    const { text } = await pdf.textOf(page)
    for (const { index, 0: sentence } of text.matchAll(SENTENCE)) {
      const words = wordsOf(sentence)
      const shared = [...words].filter((word) => wanted.has(word))
      const weight = shared.reduce((sum, word) => sum + (/\d/.test(word) ? 2 : 1), 0)
      // Of two sentences with the same words, the shorter one is more to the point.
      const score = weight - words.size / 100
      if (weight >= LEAST && score > best.score) {
        best = { score, page, start: index, end: index + sentence.length }
      }
    }
  }
  if (best.score === 0) return null
  const boxes = await pdf.boxesOf(best.page, best.start, best.end)
  return boxes.length > 0 ? { page: best.page, boxes } : null
}

/** Only how each word starts, so that "retrieved" and "retrieval" are the same. */
function wordsOf(text: string): Set<string> {
  const numbers = text.replace(/(\d) ([.,]) ?(?=\d)/g, '$1$2')
  const words = numbers.toLowerCase().match(/\d+(?:[.,]\d+)*|\p{L}{4,}/gu) ?? []
  return new Set(words.filter((word) => !COMMON.has(word)).map((word) => word.slice(0, 6)))
}
