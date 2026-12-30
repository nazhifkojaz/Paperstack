import { describe, expect, test } from 'vitest'
import { readPages } from '@/reader/autoHighlight'
import { findEvidence } from '@/reader/evidence'
import { boxesOfText, boxOnPage, joinLines, turnBox } from '@/reader/pdf/boxes'
import { findQuote } from '@/reader/pdf/findQuote'
import { joinSplitWords, readPageText, simplify, type TextItem } from '@/reader/pdf/pageText'

const LETTER = { width: 612, height: 792 }

function item(str: string, x = 72, y = 700, width = str.length * 6): TextItem {
  return { str, width, height: 12, transform: [12, 0, 0, 12, x, y] }
}

function pageOf(...lines: string[]) {
  return readPageText(lines.map((line, index) => item(line, 72, 700 - index * 14)))
}

describe('the text of a page', () => {
  test('is one string, with a space between pieces where there is none', () => {
    const page = readPageText([item('Deep'), item('learning '), item('works')])
    expect(page.text).toBe('Deep learning works')
    expect(page.items.map(({ start, end }) => [start, end])).toEqual([
      [0, 4],
      [5, 14],
      [14, 19],
    ])
  })

  test('is simplified without losing where each letter was', () => {
    expect(simplify('“A – B’s”').plain).toBe('"a - b\'s"')
    expect(simplify('co\u00adop\u200b • x').plain).toBe('coop * x')
    const { plain, toText } = simplify('E\uFB03cient  \uFB01ts 𝑥²')
    expect(plain).toBe('efficient fits x2')
    // "f", "f" and "i" are one letter in the file, and so is the letter x, which
    // takes two places.
    expect(toText).toEqual([0, 1, 1, 1, 2, 3, 4, 5, 6, 7, 9, 9, 10, 11, 12, 13, 15])
  })

  test('has words put together that were split at the end of a line', () => {
    const { joined, toPlain } = joinSplitWords('we con- sider state-of-the-art - x')
    expect(joined).toBe('we consider state-of-the-art - x')
    expect(toPlain[6]).toBe(8)
  })
})

describe('finding a quote', () => {
  const page = pageOf(
    'We con-',
    'sider the \uFB01rst model. It outperforms every baseline on',
    'open-domain question answering by a wide margin, as shown in Table 2.',
  )
  const found = (quote: string) => {
    const match = findQuote(page, quote)
    return match && [page.text.slice(match.start, match.end), match.score]
  }

  test('word for word, or written in another way', () => {
    expect(found('every baseline')).toEqual(['every baseline', 1])
    expect(found('THE first   model')).toEqual(['the \uFB01rst model', 0.95])
    expect(found('We consider the first')).toEqual(['We con- sider the \uFB01rst', 0.9])
  })

  test('when the words at its ends are different', () => {
    expect(found('Xt outperforms every baseline on closed')).toEqual([
      'outperforms every baseline on',
      0.7,
    ])
  })

  test('when some words are different', () => {
    const quote = 'It outperforms all baselines on open-domain question answering by a margin'
    const [text, score] = found(quote) ?? []
    expect(text).toMatch(/^It outperforms every baseline on open-domain .* margin/)
    expect(score).toBeLessThan(0.6)
  })

  test('but not when it is something else', () => {
    expect(found('Zebras quietly juggled forty-six umbrellas')).toBeNull()
    expect(found('  ')).toBeNull()
    expect(findQuote(readPageText([]), 'words')).toBeNull()
  })
})

describe('boxes', () => {
  test('cover a part of a line, in proportion', () => {
    const page = readPageText([item('abcdefghij', 100, 692, 60)])
    const [box] = boxesOfText(page, 5, 10, LETTER)
    expect(box?.x).toBeCloseTo(130 / 612)
    expect(box?.w).toBeCloseTo(30 / 612)
    expect(box?.y).toBeCloseTo((792 - 692 - 12) / 792)
    expect(box?.h).toBeCloseTo(12 / 792)
  })

  test('follow the letters, which aren’t equally wide', () => {
    const page = readPageText([item('iiiiiWWWWW', 100, 692, 60)])
    const widthOf = (text: string) => text.replaceAll('W', '     ').length
    const [box] = boxesOfText(page, 5, 10, LETTER, widthOf)
    expect(box?.x).toBeCloseTo(110 / 612)
    expect(box?.w).toBeCloseTo(50 / 612)
  })

  test('are joined on a line, and leave out the spaces around it', () => {
    const words = [item(' one', 72, 700), item('two ', 100, 700), item('three', 72, 686)]
    const page = readPageText(words)
    const boxes = boxesOfText(page, 0, page.text.length, LETTER)
    expect(boxes).toHaveLength(2)
    expect(boxes[0]?.x).toBeCloseTo(78 / 612)
    expect(boxesOfText(page, 3, 3, LETTER)).toEqual([])
  })

  test('turn with the page, and back', () => {
    const box = { x: 0.1, y: 0.2, w: 0.3, h: 0.05 }
    const turned = turnBox(box, 90)
    expect([turned.x, turned.y, turned.w, turned.h].map((side) => +side.toFixed(2))).toEqual([
      0.75, 0.1, 0.05, 0.3,
    ])
    for (const degrees of [0, 90, 180, 270, 450]) {
      const back = turnBox(turnBox(box, degrees), -degrees)
      expect(back.x).toBeCloseTo(box.x)
      expect(back.y).toBeCloseTo(box.y)
      expect(back.h).toBeCloseTo(box.h)
    }
  })

  test('of a selection: one for each line, and columns stay apart', () => {
    const rect = (left: number, top: number, right: number, bottom = top + 12) => ({
      left,
      top,
      right,
      bottom,
    })
    expect(
      joinLines([
        rect(10, 0, 50),
        rect(51, 1, 90), // the next word, a little lower
        rect(200, 0, 250), // the other column
        rect(10, 14, 60),
        rect(10, 14, 10), // nothing
        rect(0, 0, 300, 400), // the whole page
      ]),
    ).toEqual([rect(10, 0, 90, 13), rect(200, 0, 250, 13), rect(10, 14, 60)])
    expect(joinLines([])).toEqual([])
  })

  test('from the screen stay on the page', () => {
    const page = { left: 100, top: 100, right: 300, bottom: 500 }
    const box = boxOnPage({ left: 50, top: 200, right: 200, bottom: 300 }, page, 0)
    expect(box).toEqual({ x: 0, y: 0.25, w: 0.5, h: 0.25 })
  })
})

describe('what an answer refers to', () => {
  const pages = [
    pageOf('Retrieval helps. We compare with BART et al. on three sets of questions.'),
    pageOf(
      'RAG was more factual in 42 . 7% of cases.',
      'BART et al. were in 7.1%. That is all.',
    ),
  ]
  const pdf = {
    pageCount: pages.length,
    textOf: (page: number) => Promise.resolve(pages[page - 1] ?? pageOf('')),
    boxesOf: (_page: number, start: number, end: number) =>
      Promise.resolve([{ x: start, y: 0, w: end, h: 1 }]),
  }

  test('is the sentence with the most words in common', async () => {
    const claim = 'People found RAG more factual (42.7%)'
    expect(await findEvidence(pdf, { first: 1, last: 2, claim })).toEqual({
      page: 2,
      boxes: [{ x: 0, y: 0, w: 41, h: 1 }],
    })
  })

  test('isn’t cut off after "et al."', async () => {
    const claim = 'BART and others were in 7.1%'
    expect(await findEvidence(pdf, { first: 2, last: 2, claim })).toEqual({
      page: 2,
      boxes: [{ x: 42, y: 0, w: 67, h: 1 }],
    })
  })

  test('ends where the next section begins', async () => {
    const text = 'It uses the known outputs at positions before i . 3.2 Attention maps things.'
    const paper = { ...pdf, pageCount: 1, textOf: () => Promise.resolve(pageOf(text)) }
    const claim = 'positions before use known outputs'
    const found = await findEvidence(paper, { first: 1, last: 1, claim })
    expect(found?.boxes).toEqual([{ x: 0, y: 0, w: text.indexOf(' 3.2'), h: 1 }])
  })

  test('isn’t guessed when nothing fits', async () => {
    const claim = 'It uses a transformer with attention'
    expect(await findEvidence(pdf, { first: 2, last: 9, claim })).toBeNull()
  })
})

test('page ranges as people write them', () => {
  expect(readPages('1-3, 7', 19)).toEqual([1, 2, 3, 7])
  expect(readPages('2–3,2', 19)).toEqual([2, 3])
  for (const wrong of ['', '0', '20', '3-1', 'all', '1-'])
    expect(readPages(wrong, 19)).toBeNull()
})
