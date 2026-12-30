import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Briefing, Connections, Line, Piece, Row } from 'api-client'
import { describe, expect, test, vi } from 'vitest'
import { paperFinder } from '@/chat/names'
import { CARD, drawMap, pathBetween } from '@/collection/map'
import { readCollectionSearch } from '@/collection/search'
import { asSentences } from '@/collection/sentences'
import { answering, library, openApp, page, paper, Refusal } from '@/test/app'

const ID = '11111111-1111-4111-8111-111111111111'
const at = `/v2/collections/${ID}`

const paperId = (number: number) => `00000000-0000-4000-8000-00000000000${number}`
const attention = paper({
  id: paperId(1),
  key: 'vaswani2017',
  title: 'Attention Is All You Need',
  authors: ['Vaswani', 'Shazeer', 'Parmar'],
  year: 2017,
  about: 'Leaves out recurrence.',
})
const rag = paper({
  id: paperId(2),
  title: 'Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks',
})
const selfRag = paper({
  id: paperId(3),
  key: 'asai2023',
  title: 'Self-RAG: Learning to Retrieve, Generate, and Critique through Self-Reflection',
  authors: ['Asai'],
  author_count: 1,
  year: 2023,
  summary: 'none',
})
const papers = [attention, rag, selfRag]

const row = (paper_id: string, change: Partial<Row> = {}): Row => ({
  paper_id,
  state: 'ready',
  error: null,
  problem: 'Slow training',
  method: 'Attention only',
  dataset: 'WMT 2014',
  result: 'BLEU 28.4',
  edited: [],
  ...change,
})
const emptyRow = row(selfRag.id, {
  state: 'empty',
  problem: null,
  method: null,
  dataset: null,
  result: null,
})

const none: Briefing = {
  state: 'none',
  error: null,
  is_outdated: false,
  written_at: null,
  papers_used: 0,
  papers_over_limit: 0,
  text: [],
  themes: [],
  disagreements: [],
  gaps: [],
  lineages: [],
}
const piece = (text: string, paper_id: string | null = null): Piece => ({ text, paper_id })
const written: Briefing = {
  ...none,
  state: 'ready',
  papers_used: 2,
  text: [
    [
      piece('Attention replaces recurrence '),
      piece('[1]', attention.id),
      piece('. Looking things up helps '),
      piece('[2]', rag.id),
      piece('.'),
    ],
  ],
  gaps: [{ title: 'No one measures cost', text: [piece('None of them.')], papers: [rag.id] }],
}

const connected: Connections = {
  state: 'ready',
  is_outdated: false,
  lines: [
    { source: rag.id, target: attention.id, kind: 'cites' },
    { source: selfRag.id, target: rag.id, kind: 'cites' },
    { source: selfRag.id, target: attention.id, kind: 'similar' },
  ],
  papers_over_limit: 0,
  without_references: [],
  suggestions: [
    {
      id: 'W1',
      title: 'BERT',
      authors: ['Devlin', 'Chang'],
      year: 2019,
      doi: '10.18653/v1/N19-1423',
      cited_by: 2,
      paper_id: null,
      is_here: false,
    },
  ],
}

type Handlers = NonNullable<Parameters<typeof openApp>[1]>

const openCollection = (search = '', handlers: Handlers = {}) =>
  openApp(`/collections/${ID}${search}`, {
    'GET /v2/library': library({
      collections: [{ id: ID, name: 'Search and text', parent_id: null, papers: 3 }],
    }),
    'GET /v2/papers': page(...papers),
    [`GET ${at}`]: { id: ID, name: 'Search and text', papers },
    [`GET ${at}/table`]: { rows: [row(attention.id), row(rag.id), emptyRow] },
    [`GET ${at}/briefing`]: written,
    [`GET ${at}/connections`]: connected,
    'GET /v1/chat/conversations': [],
    ...handlers,
  })

// --- small rules -------------------------------------------------------------

test('an address only keeps what makes sense', () => {
  expect(
    readCollectionSearch({ tab: 'map', chat: true, paper: rag.id, show: 'unread' }),
  ).toEqual({ tab: 'map', chat: true, paper: rag.id, show: 'unread' })
  expect(readCollectionSearch({ tab: 'papers', chat: 1, paper: 'x' })).toEqual({})
})

describe('the map', () => {
  const some = (years: (number | null)[]) =>
    years.map((year, at) => paper({ id: String(at), year }))

  test('goes from left to right by year, and shows where years are missing', () => {
    const { years, spots, width } = drawMap(some([2017, 2018, 2021, 2023, null]), [])
    expect(years.map(({ label, isEmpty }) => (isEmpty ? `(${label})` : label))).toEqual([
      '2017',
      '2018',
      '(2019–2020)',
      '2021',
      '(2022)',
      '2023',
      'No year',
    ])
    const xs = ['0', '1', '2', '3', '4'].map((id) => spots.get(id)?.x ?? 0)
    expect(xs).toEqual(xs.toSorted((a, b) => a - b))
    expect(width).toBeGreaterThan(Math.max(...xs) + CARD.width)
  })

  test('never puts two papers in the same place', () => {
    const many = some(Array.from({ length: 40 }, (_, at) => 2017 + (at % 3)))
    const { spots, height } = drawMap(many, [])
    const all = [...spots.values()]
    expect(all).toHaveLength(40)
    for (const [index, one] of all.entries()) {
      expect(one.y).toBeGreaterThan(0)
      expect(one.y + CARD.height).toBeLessThan(height)
      for (const two of all.slice(index + 1)) {
        const isApart =
          Math.abs(one.x - two.x) >= CARD.width || Math.abs(one.y - two.y) >= CARD.height
        expect(isApart).toBe(true)
      }
    }
  })

  test('places papers near what they are connected to', () => {
    const line = (source: string, target: string): Line => ({ source, target, kind: 'cites' })
    const { spots } = drawMap(some([2017, 2017, 2018, 2018]), [line('2', '1'), line('3', '0')])
    const y = (id: string) => spots.get(id)?.y ?? 0
    expect(y('0')).toBeLessThan(y('1'))
    expect(y('3')).toBeLessThan(y('2'))
  })

  test('draws a line between papers of the same year around the side', () => {
    expect(pathBetween({ x: 0, y: 0 }, { x: 0, y: 200 })).toBe(
      'M 100 38 C 250 38 250 238 100 238',
    )
  })
})

test('text with papers in it is cut into sentences', () => {
  const pieces = [
    piece('Lewis et al. say so '),
    piece('[1]', rag.id),
    piece('. It is 3.5 times faster. Is it? '),
    piece('[2]', attention.id),
  ]
  const shown = asSentences(pieces).map((sentence) =>
    sentence.map(({ text, paper_id }) => paper_id ?? text).join(''),
  )
  expect(shown).toEqual([
    `Lewis et al. say so ${rag.id}.`,
    'It is 3.5 times faster.',
    'Is it?',
    attention.id,
  ])
})

describe('the paper that an answer names', () => {
  const nameOf = (name: string, sources: string[] = []) =>
    paperFinder(papers, new Set(sources))(name)?.label

  test('is found by its key, title, initials or author', () => {
    expect(nameOf('vaswani2017')).toBe('vaswani2017')
    expect(nameOf('Attention Is All')).toBe('vaswani2017')
    expect(nameOf('Self-RAG')).toBe('asai2023')
    expect(nameOf('RAG', [rag.id])).toBe('lewis2020')
    expect(nameOf('Vaswani et al., 2017')).toBe('vaswani2017')
    expect(nameOf('Asai 2023')).toBe('asai2023')
  })

  test('is not guessed', () => {
    expect(nameOf('BERT')).toBeUndefined()
    expect(nameOf('RAG')).toBeUndefined() // could be two of them
    expect(nameOf('Vaswani 2019')).toBeUndefined()
    expect(nameOf('…')).toBeUndefined()
  })
})

// --- the page ----------------------------------------------------------------

test('shows its papers, and the other views by address', async () => {
  const app = openCollection()
  expect(await screen.findByRole('heading', { name: 'Search and text' })).toBeVisible()
  expect(await screen.findByRole('link', { name: attention.title })).toBeVisible()
  expect(app.callsTo('GET /v2/papers')[0]?.query.get('collection_id')).toBe(ID)
  expect(await screen.findByText('3 papers')).toBeVisible()

  await userEvent.click(screen.getByRole('button', { name: 'Compare' }))
  expect(app.address()).toBe(`/collections/${ID}?tab=compare`)
  expect(await screen.findByRole('table')).toBeVisible()
  await userEvent.click(screen.getByRole('button', { name: 'Papers' }))
  expect(app.address()).toBe(`/collections/${ID}`)
})

test.each([404, 422])('says so when there is no such collection (%i)', async (status) => {
  openCollection('', { [`GET ${at}`]: new Refusal(status, 'Collection not found') })
  expect(await screen.findByRole('heading', { name: 'There is nothing here' })).toBeVisible()
  expect(screen.getByRole('link', { name: 'Go to your library' })).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Add a paper' })).toBeNull()
})

const isScreen = (isWide: boolean) => {
  vi.stubGlobal('matchMedia', () => ({
    matches: isWide,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }))
}

test('on a phone, another view closes the chat that lies over it', async () => {
  isScreen(false)
  const app = openCollection('?chat=true', { 'GET /v1/chat/conversations': [] })
  expect(await screen.findByRole('complementary')).toBeVisible()
  await userEvent.click(screen.getByRole('button', { name: 'Map' }))
  expect(app.address()).toBe(`/collections/${ID}?tab=map`)
  expect(screen.queryByRole('complementary')).toBeNull()
})

test('a phone shows a list instead of the map', async () => {
  isScreen(false)
  openCollection('?tab=map')
  await userEvent.click(await screen.findByRole('button', { name: /^Attention Is All/ }))
  expect(screen.getByText('Leaves out recurrence.')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Show as a map' })).toBeVisible()
})

test('a cell of the table can be corrected', async () => {
  const user = userEvent.setup()
  const path = `PATCH /v1/pdfs/${attention.id}/summary`
  let isDown = true
  const app = openCollection('?tab=compare', {
    [path]: () => (isDown ? new Refusal(500, 'Not now') : {}),
  })
  await user.click(
    await screen.findByRole('button', { name: 'Result, vaswani2017: BLEU 28.4' }),
  )
  const area = screen.getByRole('textbox', { name: 'Result, vaswani2017' })
  await user.type(area, '1{Escape}')
  expect(screen.getByRole('button', { name: 'Result, vaswani2017: BLEU 28.4' })).toHaveFocus()
  expect(app.callsTo(path)).toHaveLength(0)

  await user.keyboard('{Enter}')
  await user.type(screen.getByRole('textbox'), ' and 41.8{Enter}')
  expect(await screen.findByRole('alert')).toHaveTextContent('Not now')
  isDown = false
  await user.type(screen.getByRole('textbox'), '{Enter}')
  const cell = await screen.findByRole('button', { name: /BLEU 28.4 and 41.8\s*edited by you/ })
  expect(cell).toBeVisible()
  expect(app.callsTo(path).at(-1)?.body).toEqual({ result: 'BLEU 28.4 and 41.8' })
})

test('fills in empty rows, and tries failed ones again', async () => {
  const user = userEvent.setup()
  let rows = [
    row(attention.id, { state: 'failed', error: 'The model gave no answer.', problem: null }),
    row(rag.id),
    emptyRow,
  ]
  const writing = (id: string) => () => {
    rows = rows.map((row) => (row.paper_id === id ? { ...row, state: 'writing' } : row))
    return {}
  }
  const again = `POST /v1/pdfs/${attention.id}/summary`
  const fill = `POST /v1/collections/${ID}/summaries`
  const app = openCollection('?tab=compare', {
    [`GET ${at}/table`]: () => ({ rows }),
    [again]: writing(attention.id),
    [fill]: writing(selfRag.id),
  })
  expect(await screen.findByText('Not filled in yet')).toBeVisible()
  expect(screen.getByText(/The model gave no answer/)).toBeVisible()
  expect(await screen.findByText('PaperFast, 62 credits left today')).toBeVisible()

  await user.click(screen.getByRole('button', { name: 'Try again for vaswani2017' }))
  expect(await screen.findByText(/Filling in one row/)).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Fill in the empty row' }))
  expect(await screen.findByText(/Filling in 2 rows/)).toBeVisible()
  expect(screen.queryByRole('button', { name: /^Fill in/ })).toBeNull()
  expect(app.callsTo(fill)).toHaveLength(1)
})

test('shows on the map what a paper cites', async () => {
  isScreen(true)
  const user = userEvent.setup()
  const app = openCollection('?tab=map')
  const map = await screen.findByRole('region', { name: 'Map' })
  await waitFor(() => expect(map.querySelectorAll('path')).toHaveLength(2))
  await user.click(screen.getByRole('checkbox', { name: 'Similar content' }))
  expect(map.querySelectorAll('path')).toHaveLength(3)

  await user.click(within(map).getByRole('button', { name: /lewis2020/ }))
  expect(app.address()).toBe(`/collections/${ID}?tab=map&paper=${rag.id}`)
  const picked = within(screen.getByRole('region', { name: 'Picked paper' }))
  expect(picked.getByRole('heading', { name: rag.title })).toBeVisible()
  await user.click(picked.getByRole('button', { name: 'vaswani2017' }))
  expect(await screen.findByRole('heading', { name: attention.title })).toBeVisible()

  await user.click(screen.getByRole('button', { name: 'Show as a list' }))
  expect(screen.getByRole('button', { name: /Attention Is All You Need/ })).toHaveTextContent(
    'cites 0 here, cited by 1',
  )
  expect(app.callsTo(`POST ${at}/connections`)).toHaveLength(0)
})

test('works out the connections by itself, but only once', async () => {
  const outdated = { ...connected, is_outdated: true }
  const app = openCollection('?tab=insights', {
    [`GET ${at}/connections`]: outdated,
    [`POST ${at}/connections`]: outdated,
    [`POST ${at}/suggestions/W1`]: { paper: { ...rag, has_file: false }, is_new: true },
  })
  const add = await screen.findByRole('button', { name: 'Add it here: BERT' })
  expect(screen.getByText('Cited by 2 of your 3')).toBeVisible()
  await userEvent.click(add)
  expect(await screen.findByText('Added')).toBeVisible()
  expect(screen.getByText(/There is no free copy/)).toBeVisible()
  await waitFor(() => expect(app.callsTo(`GET ${at}/connections`).length).toBeGreaterThan(1))
  expect(app.callsTo(`POST ${at}/connections`)).toHaveLength(1)
})

test('a briefing shows where it uses a paper', async () => {
  const user = userEvent.setup()
  openCollection('?tab=insights')
  expect(await screen.findByText(/Written from 2 papers/)).toBeVisible()
  expect(screen.getByText(/asai2023 isn’t summarised yet/)).toBeVisible()
  const list = within(screen.getByRole('region', { name: 'Papers in the briefing' }))
  expect(list.queryByRole('button', { name: /asai2023/ })).toBeNull()

  await user.click(list.getByRole('button', { name: 'lewis2020 2×' }))
  const marked = [...document.querySelectorAll('mark')].map(({ textContent }) => textContent)
  expect(marked).toEqual(['Looking things up helps lewis2020.', 'No one measures cost'])
  await user.click(list.getByRole('button', { name: 'lewis2020 2×' }))
  expect(document.querySelector('mark')).toBeNull()
})

test('writes a briefing', async () => {
  let briefing = none
  openCollection('?tab=insights', {
    [`GET ${at}/briefing`]: () => briefing,
    [`POST ${at}/briefing`]: () => (briefing = { ...none, state: 'writing' }),
  })
  await userEvent.click(await screen.findByRole('button', { name: 'Write the briefing' }))
  expect(await screen.findByText(/Writing the briefing/)).toBeVisible()
  briefing = written
  expect(await screen.findByRole('heading', { name: 'What they say together' })).toBeVisible()
})

test('a briefing needs two summaries', async () => {
  openCollection('?tab=insights', {
    [`GET ${at}`]: { id: ID, name: 'Search and text', papers: [attention, selfRag] },
    [`GET ${at}/briefing`]: none,
  })
  await userEvent.click(await screen.findByRole('link', { name: 'Go to Compare' }))
  expect(await screen.findByRole('table')).toBeVisible()
})

test('answers about the papers lead to the page they cite', async () => {
  const user = userEvent.setup()
  const answer = answering()
  const messages: object[] = []
  const app = openCollection('?tab=compare', {
    'POST /v1/chat/conversations': { id: 'talk', title: null, created_at: '', updated_at: '' },
    'GET /v1/chat/conversations/talk/messages': () => messages,
    'POST /v1/chat/conversations/talk/stream': answer.response,
  })
  await user.click(await screen.findByRole('button', { name: 'Ask these papers' }))
  expect(app.address()).toBe(`/collections/${ID}?tab=compare&chat=true`)
  const chat = within(
    await screen.findByRole('complementary', { name: 'Chat with these papers' }),
  )
  await user.click(await chat.findByRole('button', { name: 'What do these papers agree on?' }))
  await waitFor(() =>
    expect(app.callsTo('POST /v1/chat/conversations')[0]?.body).toEqual({ collection_id: ID }),
  )
  const content = 'It needs no recurrence [Attention, p.4]. Others differ [BERT, p.2].'
  const context_chunks = [{ chunk_id: 'c', page_number: 4, snippet: '', pdf_id: attention.id }]
  messages.push({ id: 'a', role: 'assistant', content, context_chunks, created_at: '' })
  await answer.send({ type: 'token', token: content })
  await answer.send({ type: 'done', message_id: 'a', context_chunks })

  const link = await chat.findByRole('link', { name: 'vaswani2017, p. 4' })
  expect(link).toHaveAttribute('href', `/papers/${attention.id}?page=4`)
  expect(chat.getByText(/\[BERT, p\.2\]/)).toBeVisible() // we don't have that one
})

test('exports the papers', async () => {
  const saved: string[] = []
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    saved.push(this.download)
  })
  URL.createObjectURL = () => 'blob:x'
  URL.revokeObjectURL = () => undefined
  const app = openCollection('', {
    'POST /v2/papers/bibtex': { bibtex: '@article{}' },
    [`GET /v1/collections/${ID}/export`]: () =>
      new Response('# Search', { headers: { 'content-type': 'text/markdown' } }),
  })
  const button = await screen.findByRole('button', { name: 'Export' })
  await waitFor(() => expect(button).toBeEnabled())
  await userEvent.click(button)
  await userEvent.click(screen.getByRole('button', { name: /BibTeX/ }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  await userEvent.click(button)
  await userEvent.click(screen.getByRole('button', { name: /Reading list/ }))
  await waitFor(() => expect(saved).toEqual(['Search and text.bib', 'Search and text.md']))
  expect(app.callsTo(`GET /v1/collections/${ID}/export`)[0]?.query.get('format')).toBe(
    'markdown',
  )
  vi.restoreAllMocks()
})
