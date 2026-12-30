import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Highlight, HighlightList, NewHighlight } from 'api-client'
import { beforeEach, expect, test, vi } from 'vitest'
import type { Heading } from '@/reader/pdf/openPdf'
import { readPageText } from '@/reader/pdf/pageText'
import type { ViewState } from '@/reader/pdf/PaperView'
import { readable, type SelectedText, withoutPageNumber } from '@/reader/pdf/selection'
import { answering, type Call, openApp, page, paper, Refusal } from '@/test/app'

// jsdom can't draw or lay out a page. These stand in for pdf.js: the paper has three
// pages with one line of text on each, and tests set what is on the screen.
const fake = vi.hoisted(() => ({
  view: null as FakeView | null,
  selected: null as SelectedText | null,
  problem: null as Error | null,
  outline: [] as Heading[],
}))

const TEXT = [
  'We introduce the Transformer.',
  'It needs less time to train.',
  'It reaches a BLEU score of 28.4.',
]

const pdf = {
  pageCount: TEXT.length,
  textOf: (number: number) =>
    Promise.resolve(
      readPageText([
        {
          str: TEXT[number - 1] ?? '',
          width: 200,
          height: 12,
          transform: [12, 0, 0, 12, 72, 700],
        },
      ]),
    ),
  boxesOf: (_page: number, start: number) =>
    Promise.resolve([{ x: start / 100, y: 0.2, w: 0.3, h: 0.02 }]),
  outline: () => Promise.resolve(fake.outline),
}

class FakeView {
  readonly container: HTMLElement
  readonly pageCount = TEXT.length
  readonly shown: unknown[] = []
  readonly layer = document.createElement('div')
  readonly #listeners = new Set<() => void>()
  state: ViewState

  constructor(container: HTMLElement, _pdf: unknown, start: number) {
    this.container = container
    this.state = {
      page: start,
      top: { page: start, y: 0 },
      scale: 1,
      drawn: new Map([[1, { page: 1, turned: 0, layer: this.layer }]]),
      matches: { current: 0, total: 0 },
      leftFrom: null,
    }
    this.layer.dataset['testid'] = 'marks'
    container.append(this.layer)
    fake.view = this
  }
  subscribe = (listener: () => void) => {
    this.#listeners.add(listener)
    return () => this.#listeners.delete(listener)
  }
  set(change: Partial<ViewState>) {
    this.state = { ...this.state, ...change }
    this.#listeners.forEach((listener) => {
      listener()
    })
  }
  show = (...place: unknown[]) => this.shown.push(place)
  placeOf = (page: number, { y }: { y: number }) => ({ page, y })
  pointOn = () => ({ page: 1, point: { x: 0.15, y: 0.21 } })
  find = (words: string) => {
    this.set({ matches: { current: words ? 1 : 0, total: words ? 7 : 0 } })
  }
  leave = () => undefined
  fitAgain = () => undefined
  close = () => undefined
}

vi.mock('@/reader/pdf/PaperView', () => ({ PaperView: FakeView }))
vi.mock('@/reader/pdf/openPdf', () => ({
  openPdf: () => ({
    pdf: fake.problem ? Promise.reject(fake.problem) : Promise.resolve(pdf),
    close: () => undefined,
  }),
  openingProblem: () => 'This PDF is locked with a password.',
}))
vi.mock('@/reader/pdf/selection', async (original) => ({
  ...(await original<object>()),
  readSelection: () => fake.selected,
}))

const PAPER = paper().id
const API = `/v2/papers/${PAPER}`
const colors: HighlightList['colors'] = [
  { color: 'findings', label: 'Findings' },
  { color: 'methods', label: 'Methods' },
]
const MINE = { id: 'mine', name: 'My highlights', is_auto: false }
const QUICK = { id: 'quick', name: 'Quick highlights', is_auto: true }

function highlight(change: Partial<Highlight> = {}): Highlight {
  return {
    id: 'one',
    set_id: 'mine',
    page: 1,
    kind: 'text',
    boxes: [{ x: 0.1, y: 0.2, w: 0.3, h: 0.02 }],
    text: 'We introduce the Transformer.',
    color: 'findings',
    note: null,
    explanation: null,
    paraphrase: null,
    ...change,
  }
}

function openPaper(
  highlights: Highlight[] = [],
  handlers: Parameters<typeof openApp>[1] = {},
  search = '',
) {
  const list: HighlightList = { colors, sets: [MINE], highlights }
  return openApp(`/papers/${PAPER}${search}`, {
    [`GET ${API}`]: paper({ last_page: 2 }),
    [`GET ${API}/highlights`]: list,
    [`GET ${API}/sections`]: [],
    [`PUT ${API}/place`]: undefined,
    [`GET /v1/auto-highlight/cache/${PAPER}`]: [],
    'GET /v1/chat/conversations': [],
    ...handlers,
  })
}

/** The notes, once the paper is there too. */
async function notes() {
  await screen.findByRole('textbox', { name: 'Page' })
  return within(await screen.findByRole('complementary', { name: 'Notes' }))
}

/** Selects text, as far as the app can tell. */
function select(text: string) {
  const line = { left: 0, top: 0, right: 100, bottom: 10 }
  const box = { x: 0.1, y: 0.4, w: 0.2, h: 0.02 }
  const part = { page: 1, boxes: [box], text, before: '', after: '' }
  fake.selected = { parts: [part], text, first: line, last: line }
  const pages = screen.getByRole('region', { name: 'Pages' })
  fireEvent.pointerDown(pages)
  fireEvent.pointerUp(pages)
}

beforeEach(() => {
  Object.assign(fake, { view: null, selected: null, problem: null, outline: [] })
  let isWide = true
  vi.stubGlobal('matchMedia', () => ({
    get matches() {
      return isWide
    },
    addEventListener: () => undefined,
    removeEventListener: () => (isWide = true),
  }))
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe = () => undefined
      disconnect = () => undefined
    },
  )
  Element.prototype.scrollIntoView = () => undefined
})

test('opens where someone stopped reading, and remembers the next place', async () => {
  const app = openPaper()
  const field = await screen.findByRole('textbox', { name: 'Page' })
  expect(field).toHaveValue('2')
  expect(screen.getByText('of 3')).toBeVisible()
  expect(screen.getByRole('heading', { name: 'Retrieval-Augmented Generation' })).toBeVisible()

  act(() => fake.view?.set({ page: 3 }))
  expect(field).toHaveValue('3')
  await userEvent.click(screen.getByRole('link', { name: 'Back to library' }))
  await screen.findByRole('heading', { name: 'All papers' })
  const [saved] = app.callsTo(`PUT ${API}/place`)
  expect(saved?.body).toEqual({ page: 3 })
})

test('the page in the address comes first', async () => {
  openPaper([], {}, '?page=1&panel=none')
  expect(await screen.findByRole('textbox', { name: 'Page' })).toHaveValue('1')
  expect(screen.queryByRole('complementary')).toBeNull()
})

test('says why a file can’t be shown, and lets people download it', async () => {
  fake.problem = new Error('locked')
  openPaper()
  expect(await screen.findByText('This PDF is locked with a password.')).toBeVisible()
  const file = screen.getByRole('link', { name: 'Download the file' })
  expect(file).toHaveAttribute('href', `/v1/pdfs/${PAPER}/content`)
})

test('gets the PDF of a linked paper, or lets people add it', async () => {
  const linked = paper({ has_file: false, source_url: 'https://journal.test/1' })
  const app = openPaper([], {
    [`GET ${API}`]: linked,
    [`POST ${API}/file`]: new Refusal(422, 'No free PDF found there.'),
    [`PUT ${API}/file`]: paper(),
  })
  expect(await screen.findByText('No free PDF found there.')).toBeVisible()
  expect(screen.getByRole('link', { name: 'Open journal.test' })).toHaveAttribute(
    'href',
    'https://journal.test/1',
  )
  const file = new File(['%PDF-1.7'], 'p.pdf', { type: 'application/pdf' })
  await userEvent.upload(screen.getByTestId('files'), file)
  expect(await screen.findByRole('textbox', { name: 'Page' })).toBeVisible()
  expect(app.callsTo(`PUT ${API}/file`)).toHaveLength(1)
})

test('shows the outline, with the colours used in each section', async () => {
  fake.outline = [
    { title: 'Introduction', level: 1, page: 1, y: 0.1 },
    { title: 'Training', level: 1, page: 2, y: 0.5 },
  ]
  openPaper([highlight()], {}, '?page=1')
  const outline = within(await screen.findByRole('navigation', { name: 'Outline' }))
  const [intro, training] = outline.getAllByRole('button')
  expect(intro).toHaveTextContent('Introduction1')
  expect(intro).toHaveAttribute('aria-current', 'location')
  act(() => fake.view?.set({ page: 2, top: { page: 2, y: 0.6 } }))
  expect(training).toHaveAttribute('aria-current', 'location')

  await userEvent.click(training as HTMLElement)
  expect(fake.view?.shown.at(-1)).toEqual([{ title: 'Training', level: 1, page: 2, y: 0.5 }])
})

test('opens the outline over the page where it doesn’t fit next to it', async () => {
  vi.stubGlobal('matchMedia', () => ({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }))
  fake.outline = [
    { title: 'Introduction', level: 1, page: 1, y: 0.1 },
    { title: 'Training', level: 1, page: 2, y: 0.5 },
  ]
  openPaper([], {}, '?page=1')
  const button = await screen.findByRole('button', { name: 'Outline' })
  act(() => fake.view?.set({ page: 2, top: { page: 2, y: 0.6 } }))
  expect(screen.queryByRole('navigation', { name: 'Outline' })).toBeNull()
  await userEvent.click(button)
  expect(screen.getByRole('button', { name: /^Training/ })).toHaveFocus()
  await userEvent.click(screen.getByRole('button', { name: /^Introduction/ }))
  expect(fake.view?.shown.at(-1)).toMatchObject([{ page: 1, y: 0.1 }])
  expect(screen.queryByRole('navigation', { name: 'Outline' })).toBeNull()
  expect(screen.getByRole('region', { name: 'Pages' })).toHaveFocus()
})

test('uses the headings we found when the file has no outline', async () => {
  openPaper([], {
    [`GET ${API}/sections`]: [
      { title: 'Transformer', level: 1, page: 1 },
      { title: 'Not on this page', level: 1, page: 3 },
    ],
  })
  const outline = within(await screen.findByRole('navigation', { name: 'Outline' }))
  await userEvent.click(outline.getByRole('button', { name: /^Transformer/ }))
  expect(fake.view?.shown.at(-1)).toMatchObject([{ page: 1, y: 0.2 }])
})

test('highlights what is selected', async () => {
  const app = openPaper([highlight()], {
    [`POST ${API}/highlights`]: ({ body }: Call) =>
      highlight({ id: 'two', ...(body as Partial<NewHighlight>), set_id: 'mine' }),
  })
  await notes()
  select('less time')
  const popup = within(await screen.findByRole('dialog', { name: 'Selected text' }))
  await userEvent.click(popup.getByRole('button', { name: 'Highlight as Methods' }))

  expect(screen.queryByRole('dialog')).toBeNull()
  const card = await (await notes()).findByRole('button', { name: 'less time', expanded: true })
  expect(card).toBeVisible()
  const [saved] = app.callsTo(`POST ${API}/highlights`)
  expect(saved?.body).toMatchObject({
    page: 1,
    text: 'less time',
    color: 'methods',
    set_id: 'mine',
  })
  expect(screen.getByTestId('marks').children).toHaveLength(2)
})

test('takes a highlight back when it can’t be saved', async () => {
  openPaper([highlight()], { [`POST ${API}/highlights`]: new Refusal(422, 'Too many boxes') })
  const panel = await notes()
  select('less time')
  await userEvent.click(await screen.findByRole('button', { name: 'Highlight as Findings' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Too many boxes')
  expect(panel.queryByRole('button', { name: 'less time' })).toBeNull()
  expect(screen.getByTestId('marks').children).toHaveLength(1)
})

test('with the marker on, text is highlighted at once', async () => {
  const app = openPaper([highlight()], {
    [`POST ${API}/highlights`]: highlight({ id: 'two', color: 'methods' }),
  })
  await notes()
  await userEvent.click(screen.getByRole('button', { name: 'Marker' }))
  await userEvent.click(screen.getByRole('button', { name: 'Methods' }))
  select('less time')
  await waitFor(() => expect(app.callsTo(`POST ${API}/highlights`)).toHaveLength(1))
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('finds the place of automatic highlights, and says which ones it can’t find', async () => {
  const lost = { set_id: 'quick', boxes: [] }
  const app = openPaper([], {
    [`GET ${API}/highlights`]: {
      colors,
      sets: [QUICK],
      highlights: [
        highlight({ ...lost, id: 'near', page: 2, text: 'a “BLEU” score of 28.4' }),
        highlight({ ...lost, id: 'same', page: 2, text: 'less time to train' }),
        highlight({ ...lost, id: 'none', page: 1, text: 'Something else altogether, made up' }),
      ],
    },
    [`POST ${API}/highlights/places`]: undefined,
  })
  const panel = await notes()
  expect(await panel.findByText(/1 highlight couldn’t be placed/)).toBeVisible()
  const [saved] = app.callsTo(`POST ${API}/highlights/places`)
  expect(saved?.body).toMatchObject([
    { id: 'near', page: 3 },
    { id: 'same', page: 2, before: 'It needs ', after: '.' },
  ])
  expect(panel.getAllByRole('region').map((one) => one.getAttribute('aria-label'))).toEqual([
    'Sets',
    'Page 1',
    'Page 2',
    'Page 3',
  ])
})

test('a click on a highlight opens its note, which saves itself', async () => {
  const app = openPaper(
    [highlight(), highlight({ id: 'two', page: 3, text: 'A score' })],
    {
      'PATCH /v2/highlights/one': ({ body }: Call) => highlight(body as Partial<Highlight>),
    },
    '?panel=none',
  )
  await screen.findByRole('textbox', { name: 'Page' })
  await waitFor(() => expect(screen.getByTestId('marks').children).toHaveLength(1))
  fireEvent.click(screen.getByRole('region', { name: 'Pages' }))
  const panel = await notes()
  await userEvent.type(panel.getByRole('textbox', { name: 'Note' }), 'Important!')

  // Closing the card before the pause is over must not lose it.
  await userEvent.click(panel.getByRole('button', { name: 'A score' }))
  expect(await panel.findByText('Important!')).toBeVisible()
  await waitFor(() => expect(app.callsTo('PATCH /v2/highlights/one')).toHaveLength(1))
  expect(app.callsTo('PATCH /v2/highlights/one')[0]?.body).toEqual({ note: 'Important!' })
  expect(fake.view?.shown.at(-1)).toEqual([{ page: 3, y: 0.2 }, 'middle'])

  await userEvent.click(panel.getByRole('button', { name: 'A score' }))
  expect(panel.queryByRole('textbox', { name: 'Note' })).toBeNull()
})

test('after deleting a highlight, the next one has the focus', async () => {
  openPaper([highlight(), highlight({ id: 'two', page: 3, text: 'A score' })], {
    'DELETE /v2/highlights/one': undefined,
  })
  const panel = await notes()
  await userEvent.click(await panel.findByRole('button', { name: /We introduce/ }))
  await userEvent.click(panel.getByRole('button', { name: 'Delete' }))
  expect(panel.getByRole('button', { name: 'A score' })).toHaveFocus()
})

test('changes the colour, and asks before deleting a note', async () => {
  const app = openPaper([highlight({ note: 'Mine' })], {
    'PATCH /v2/highlights/one': highlight({ note: 'Mine', color: 'methods' }),
    'DELETE /v2/highlights/one': undefined,
  })
  const panel = await notes()
  await userEvent.click(await panel.findByRole('button', { name: /We introduce/ }))
  await userEvent.click(panel.getByRole('button', { name: 'Methods' }))
  expect(app.callsTo('PATCH /v2/highlights/one')[0]?.body).toEqual({ color: 'methods' })

  await userEvent.click(panel.getByRole('button', { name: 'Delete' }))
  await userEvent.click(panel.getByRole('button', { name: 'Keep' }))
  expect(app.callsTo('DELETE /v2/highlights/one')).toHaveLength(0)
  await userEvent.click(panel.getByRole('button', { name: 'Delete' }))
  const sure = within(panel.getByRole('group', { name: /^Delete this highlight/ }))
  await userEvent.click(sure.getByRole('button', { name: 'Delete' }))
  await waitFor(() => expect(app.callsTo('DELETE /v2/highlights/one')).toHaveLength(1))
  expect(await panel.findByText(/Select text in the paper/)).toBeVisible()
})

test('hides a set, and shows it again when something is added to it', async () => {
  const app = openPaper([highlight()], {
    [`POST ${API}/highlights`]: highlight({ id: 'two', text: 'less time' }),
  })
  const panel = await notes()
  await userEvent.click(await panel.findByRole('checkbox', { name: /My highlights/ }))
  expect(panel.queryByRole('button', { name: /We introduce/ })).toBeNull()
  expect(screen.getByTestId('marks').children).toHaveLength(0)
  expect(panel.getByText(/^All sets are hidden/)).toBeVisible()

  select('less time')
  await userEvent.click(await screen.findByRole('button', { name: 'Highlight as Findings' }))
  expect(panel.getByRole('checkbox', { name: /My highlights/ })).toBeChecked()
  expect(panel.getByRole('button', { name: /We introduce/ })).toBeVisible()
  await waitFor(() => expect(app.callsTo(`POST ${API}/highlights`)).toHaveLength(1))
})

test('adds and deletes sets', async () => {
  const app = openPaper([highlight()], {
    [`POST ${API}/highlight-sets`]: { id: 'new', name: 'For the talk', is_auto: false },
    'DELETE /v2/highlight-sets/mine': undefined,
  })
  const panel = await notes()
  await userEvent.click(await panel.findByRole('button', { name: 'New set' }))
  let dialog = within(screen.getByRole('dialog', { name: 'New set' }))
  await userEvent.type(dialog.getByRole('textbox', { name: 'Name' }), 'For the talk{Enter}')
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(app.callsTo(`POST ${API}/highlight-sets`)[0]?.body).toEqual({ name: 'For the talk' })

  await userEvent.click(panel.getByRole('button', { name: 'Edit My highlights' }))
  dialog = within(screen.getByRole('dialog'))
  await userEvent.click(dialog.getByRole('button', { name: 'Delete the set' }))
  expect(screen.getByText(/Its 1 highlight/)).toBeVisible()
  await userEvent.click(screen.getByRole('button', { name: 'Delete' }))
  await waitFor(() => expect(app.callsTo('DELETE /v2/highlight-sets/mine')).toHaveLength(1))
})

test('groups by colour, and renames a colour', async () => {
  const app = openPaper([highlight()], {
    'PUT /v2/highlight-colors/findings': [{ color: 'findings', label: 'Results' }, colors[1]],
  })
  const panel = await notes()
  await userEvent.click(await panel.findByRole('button', { name: 'By colour' }))
  const name = panel.getByRole('textbox', { name: 'Name of the colour Findings' })
  await userEvent.clear(name)
  await userEvent.type(name, 'Results{Enter}')
  expect(await panel.findByRole('region', { name: 'Results' })).toBeVisible()
  expect(app.callsTo('PUT /v2/highlight-colors/findings')[0]?.body).toEqual({
    label: 'Results',
  })
})

test('finds words in the paper', async () => {
  openPaper()
  await screen.findByRole('textbox', { name: 'Page' })
  await userEvent.keyboard('{Control>}f{/Control}')
  await userEvent.keyboard('BLEU')
  expect(screen.getByRole('searchbox', { name: 'Find in this paper' })).toHaveValue('BLEU')
  expect(screen.getByText('1 of 7')).toBeVisible()
  await userEvent.keyboard('{Escape}')
  expect(screen.queryByText('1 of 7')).toBeNull()
})

test('the library shows the new place after reading', async () => {
  const app = openPaper([], { 'GET /v2/papers': page(paper()) })
  await screen.findByRole('textbox', { name: 'Page' })
  await userEvent.click(screen.getByRole('link', { name: 'Back to library' }))
  await screen.findByRole('heading', { name: 'All papers' })
  expect(app.callsTo('GET /v2/papers')).not.toHaveLength(0)
})

test('text over the end of a page leaves out the page number', () => {
  const pieces = (...texts: string[]) => texts.map((text) => ({ text }))
  const page = pieces('It goes', '\n', ' ', '\n', '14')
  expect(withoutPageNumber(page)).toEqual(page.slice(0, 4))
  for (const other of [pieces('in', '\n', 'May 1998'), pieces('of ', '14'), []]) {
    expect(withoutPageNumber(other)).toEqual(other)
  }
})

test('selected text reads like it was typed', () => {
  expect(readable('A state-of-\nthe-art \uFB01nding, consid-\nered\nby many')).toBe(
    'A state-of-the-art finding, considered by many',
  )
})

// --- the assistant ---------------------------------------------------------------

const CHAT = '/v1/chat/conversations'
const conversation = { id: 'talk', title: null, pdf_id: PAPER, created_at: '', updated_at: '' }

/** The chat, once the paper is there too. */
async function chatPanel() {
  await screen.findByRole('textbox', { name: 'Page' })
  return within(await screen.findByRole('complementary', { name: 'Chat' }))
}

test('answers a question, and jumps to the passage it cites', async () => {
  const answer = answering()
  const messages: object[] = []
  const app = openPaper(
    [],
    {
      [`POST ${CHAT}`]: conversation,
      [`GET ${CHAT}/talk/messages`]: () => messages,
      [`POST ${CHAT}/talk/stream`]: answer.response,
    },
    '?panel=chat',
  )
  const chat = await chatPanel()
  expect(await chat.findByText('PaperFast, 62 credits left today')).toBeVisible()
  await userEvent.type(chat.getByRole('textbox'), 'How good is it?{Enter}')
  expect(await chat.findByRole('heading', { name: 'How good is it?' })).toBeVisible()
  expect(app.callsTo(`POST ${CHAT}`)[0]?.body).toEqual({ pdf_id: PAPER })

  const args = { query: 'score' }
  const step = { kind: 'tool_call', status: 'running', tool: 'search_paper', args }
  await answer.send({ type: 'step', step })
  expect(chat.getByRole('status')).toHaveTextContent('Searching for “score”')
  await answer.send({ type: 'token', token: 'It reaches a BLEU score ' })
  await answer.send({ type: 'token', token: 'of 28.4 [p.3].' })
  expect(await chat.findByText(/It reaches a BLEU score/)).toBeVisible()
  expect(chat.getByRole('button', { name: 'Stop' })).toBeVisible()

  messages.push(
    { id: 'q', role: 'user', content: 'How good is it?', created_at: '' },
    {
      id: 'a',
      role: 'assistant',
      content: 'It reaches a BLEU score of 28.4 [p.3].',
      agent_steps: [step],
      created_at: '',
    },
  )
  await answer.send({ type: 'done', message_id: 'a', agent_steps: [step] })
  expect(await chat.findByText('Searched once')).toBeVisible()
  expect(chat.getAllByRole('heading')).toHaveLength(1)

  act(() =>
    fake.view?.set({ drawn: new Map([[3, { page: 3, turned: 0, layer: fakeLayer() }]]) }),
  )
  await userEvent.click(await chat.findByRole('button', { name: 'p. 3' }))
  await waitFor(() => expect(fake.view?.shown.at(-1)).toEqual([{ page: 3, y: 0.2 }, 'middle']))
  expect(screen.getByTestId('marks').querySelectorAll('.flash')).toHaveLength(1)
})

test('shows the sentence that an answer about several papers refers to', async () => {
  const app = openPaper([])
  await screen.findByRole('textbox', { name: 'Page' })
  act(() => {
    app.history.push('/')
  })
  await screen.findByRole('searchbox')
  act(() => {
    app.history.push(`/papers/${PAPER}?page=3`, { claim: 'Its BLEU score is 28.4' })
  })
  await waitFor(() => expect(fake.view?.shown.at(-1)).toEqual([{ page: 3, y: 0.2 }, 'middle']))
})

const fakeLayer = () => fake.view?.layer ?? document.body

test('an answer goes on while the chat is closed, and can be stopped', async () => {
  const answer = answering()
  openPaper(
    [],
    {
      [`GET ${CHAT}`]: [{ ...conversation, title: 'Earlier' }],
      [`GET ${CHAT}/talk/messages`]: [],
      [`POST ${CHAT}/talk/stream`]: answer.response,
    },
    '?panel=chat',
  )
  let chat = await chatPanel()
  await userEvent.click(await chat.findByRole('button', { name: 'How did they test it?' }))
  await userEvent.click(screen.getByRole('button', { name: 'Chat' }))
  await answer.send({ token: 'On three ' })
  await userEvent.click(screen.getByRole('button', { name: 'Chat' }))
  chat = await chatPanel()
  expect(await chat.findByText('On three')).toBeVisible()

  await userEvent.click(chat.getByRole('button', { name: 'Stop' }))
  expect(await chat.findByText('Stopped. This much isn’t saved.')).toBeVisible()
  expect(chat.getByText('On three')).toBeVisible()
  expect(chat.getByRole('button', { name: 'Ask again' })).toBeVisible()
})

test('a question waits for the chat to load, even while its panel is closed', async () => {
  let load: (all: object[]) => void = () => undefined
  const done = 'data: {"token":"So."}\n\ndata: {"done":true,"message_id":"a"}\n\n'
  const app = openPaper(
    [],
    {
      [`GET ${CHAT}`]: () => new Promise((resolve) => (load = resolve)),
      [`GET ${CHAT}/talk/messages`]: [],
      [`POST ${CHAT}/talk/stream`]: () => new Response(done),
    },
    '?panel=chat',
  )
  const chat = await chatPanel()
  await userEvent.type(chat.getByRole('textbox'), 'Is it?{Enter}')
  expect(chat.getByRole('status')).toHaveTextContent('Thinking')
  await userEvent.click(screen.getByRole('button', { name: 'Chat' }))
  load([conversation])
  await waitFor(() => expect(app.callsTo(`POST ${CHAT}/talk/stream`)).toHaveLength(1))
})

test('says so when a question couldn’t even be sent', async () => {
  openPaper(
    [],
    {
      [`GET ${CHAT}`]: [],
      [`POST ${CHAT}`]: new Refusal(429, 'Too many at once.'),
    },
    '?panel=chat',
  )
  const chat = await chatPanel()
  await userEvent.click(await chat.findByRole('button', { name: 'How did they test it?' }))
  expect(await chat.findByRole('alert')).toHaveTextContent('Too many at once.')
})

test('says what went wrong, and asks the same again', async () => {
  const answers = [
    new Refusal(409, 'This paper is still being indexed. Try again in a minute.'),
    new Response('data: {"token":"Half"}\n\n'),
    new Response('data: {"error":"The answer was interrupted."}\n\n'),
    new Response('data: {"token":"Yes."}\n\ndata: {"done":true,"message_id":"a"}\n\n'),
  ]
  const asked = { role: 'user', content: 'Is it?', created_at: '' }
  const answered = { id: 'a', role: 'assistant', content: 'Yes.', created_at: '' }
  const app = openPaper(
    [],
    {
      [`GET ${CHAT}`]: [conversation],
      [`GET ${CHAT}/talk/messages`]: () => [
        { id: '1', ...asked },
        { id: '2', ...asked },
        ...(answers.length === 0 ? [answered] : []),
      ],
      [`POST ${CHAT}/talk/stream`]: () => answers.shift(),
    },
    '?panel=chat',
  )
  const chat = await chatPanel()
  // Asked twice and never answered.
  expect(await chat.findAllByRole('heading', { name: 'Is it?' })).toHaveLength(1)
  expect(chat.getByText('This wasn’t answered.')).toBeVisible()
  for (const problem of [/still being indexed/, /stopped halfway/, /interrupted/]) {
    await userEvent.click(chat.getByRole('button', { name: 'Ask again' }))
    expect(await chat.findByRole('alert')).toHaveTextContent(problem)
    expect(chat.getAllByRole('heading', { name: 'Is it?' })).toHaveLength(1)
  }
  await userEvent.click(chat.getByRole('button', { name: 'Ask again' }))
  expect(await chat.findByText('Yes.')).toBeVisible()
  expect(app.callsTo(`POST ${CHAT}/talk/stream`).map(({ body }) => body)).toEqual(
    Array(4).fill({ content: 'Is it?' }),
  )
})

test('says which questions were never answered', async () => {
  const at = { created_at: '' }
  openPaper(
    [],
    {
      [`GET ${CHAT}`]: [conversation],
      [`GET ${CHAT}/talk/messages`]: [
        { id: '1', role: 'user', content: 'Is it?', ...at },
        { id: '2', role: 'user', content: 'What is it?', ...at },
        { id: '3', role: 'assistant', content: 'A model.', ...at },
      ],
    },
    '?panel=chat',
  )
  const chat = await chatPanel()
  expect(await chat.findByText('A model.')).toBeVisible()
  expect(chat.getAllByText('This wasn’t answered.')).toHaveLength(1)
})

test('a paper without text says why it can’t be asked', async () => {
  const scan = paper({ state: 'failed', problem: 'no_text' })
  openPaper([], { [`GET ${API}`]: scan }, '?panel=chat')
  const chat = await chatPanel()
  expect(chat.getByRole('heading', { name: 'This PDF has no text to read' })).toBeVisible()
  expect(chat.queryByRole('textbox')).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: /^Notes/ }))
  expect((await notes()).queryByRole('button', { name: 'Auto-highlight' })).toBeNull()
})

test('without credits, there is nothing to ask with', async () => {
  openPaper(
    [],
    { 'GET /v1/auto-highlight/quota': { credits_remaining: 0, credits_total: 100 } },
    '?panel=chat',
  )
  const chat = await chatPanel()
  expect(await chat.findByText('You’ve used today’s credits.')).toBeVisible()
  expect(chat.queryByRole('textbox')).toBeNull()
  expect(chat.getAllByRole('button').map((button) => button.textContent)).toEqual([
    'Change model',
  ])
})

test('explains, paraphrases and asks about what is selected', async () => {
  const done = 'data: {"token":"So."}\n\ndata: {"done":true,"message_id":"a"}\n\n'
  const content = 'Paraphrase this in simpler words\n\n> less time (p. 1)'
  const app = openPaper([highlight()], {
    [`GET ${CHAT}`]: [conversation],
    [`GET ${CHAT}/talk/messages`]: [{ id: 'q', role: 'user', content, created_at: '' }],
    'POST /v2/conversations/talk/passages': () => new Response(done),
    [`POST ${CHAT}/talk/stream`]: () => new Response(done),
  })
  await notes()
  select('less\ntime')
  await userEvent.click(await screen.findByRole('button', { name: 'Paraphrase' }))
  await userEvent.click(screen.getByRole('button', { name: 'Back' }))
  expect(screen.getByRole('button', { name: 'Paraphrase' })).toHaveFocus()
  await userEvent.keyboard('{Enter}')
  await userEvent.click(screen.getByRole('button', { name: 'Simpler' }))
  const chat = await chatPanel()
  expect(screen.queryByRole('dialog')).toBeNull()
  const heading = { name: 'Paraphrase this in simpler words' }
  expect(await chat.findByRole('heading', heading)).toBeVisible()
  expect(chat.getByText('less time (p. 1)')).toBeVisible()

  select('less time')
  const popup = within(await screen.findByRole('dialog', { name: 'Selected text' }))
  await userEvent.click(popup.getByRole('button', { name: 'Ask' }))
  const field = chat.getByRole('textbox')
  await waitFor(() => expect(field).toHaveFocus())
  await userEvent.type(field, 'Than what?{Enter}')
  await waitFor(() => expect(app.callsTo(`POST ${CHAT}/talk/stream`)).toHaveLength(1))
  expect(app.callsTo(`POST ${CHAT}/talk/stream`)[0]?.body).toEqual({
    content: 'Than what?\n\n> less time (p. 1)',
  })

  // With a highlight, the answer is kept there too.
  await userEvent.click(screen.getByRole('button', { name: /^Notes/ }))
  const panel = await notes()
  await userEvent.click(await panel.findByRole('button', { name: /We introduce/ }))
  await userEvent.click(panel.getByRole('button', { name: 'Explain' }))
  await waitFor(() =>
    expect(app.callsTo('POST /v2/conversations/talk/passages')).toHaveLength(2),
  )
  expect(app.callsTo('POST /v2/conversations/talk/passages').map(({ body }) => body)).toEqual([
    { task: 'simpler', text: 'less\ntime', page: 1 },
    {
      task: 'explain',
      text: 'We introduce the Transformer.',
      page: 1,
      highlight_id: 'one',
    },
  ])
})

test('keeps several chats apart, and deletes one', async () => {
  const other = { ...conversation, id: 'other', title: 'Explain this: a\n\n> b' }
  const said = (content: string) => [
    { id: content, role: 'assistant', content, created_at: '' },
  ]
  const app = openPaper(
    [],
    {
      [`GET ${CHAT}`]: [{ ...conversation, title: 'Scores' }, other],
      [`GET ${CHAT}/talk/messages`]: said('Good ones.'),
      [`GET ${CHAT}/other/messages`]: said('It means b.'),
      [`DELETE ${CHAT}/other`]: undefined,
    },
    '?panel=chat',
  )
  const chat = await chatPanel()
  expect(await chat.findByText('Good ones.')).toBeVisible()
  await userEvent.selectOptions(chat.getByRole('combobox'), 'Explain this: a b')
  expect(await chat.findByText('It means b.')).toBeVisible()
  await userEvent.click(chat.getByRole('button', { name: 'Delete' }))
  await userEvent.click(chat.getByRole('button', { name: 'Delete' }))
  expect(await chat.findByText('Good ones.')).toBeVisible()
  expect(app.callsTo(`DELETE ${CHAT}/other`)).toHaveLength(1)
  await userEvent.click(chat.getByRole('button', { name: 'New' }))
  expect(chat.getByRole('heading', { name: 'Ask this paper anything' })).toBeVisible()
})

test('writes a summary, and lets people correct it', async () => {
  const url = `/v1/pdfs/${PAPER}/summary`
  const empty = { pdf_id: PAPER, status: 'generating', progress_pct: 0 }
  const full = { ...empty, status: 'complete', tldr: 'It works.', result: '28.4 BLEU.' }
  let summary: object = new Refusal(404, 'No summary for this PDF')
  const app = openPaper(
    [],
    {
      [`GET ${url}`]: () => summary,
      [`POST ${url}`]: () => (summary = empty),
      [`PATCH ${url}`]: {
        ...full,
        result: '28.4 BLEU, for German.',
        edited_fields: ['result'],
      },
    },
    '?panel=summary',
  )
  const panel = within(await screen.findByRole('complementary', { name: 'Summary' }))
  await userEvent.click(await panel.findByRole('button', { name: 'Write a summary' }))
  expect(await panel.findByText(/Writing the summary/)).toBeVisible()
  summary = full
  expect(await panel.findByText('It works.')).toBeVisible()
  expect(panel.queryByRole('heading', { name: 'Method' })).toBeNull()

  await userEvent.click(panel.getByRole('button', { name: 'Edit' }))
  await userEvent.type(
    panel.getByRole('textbox', { name: 'Result' }),
    '{Backspace}, for German.',
  )
  await userEvent.click(panel.getByRole('button', { name: 'Save' }))
  expect(await panel.findByText('What you wrote yourself stays as it is.')).toBeVisible()
  expect(app.callsTo(`PATCH ${url}`)[0]?.body).toEqual({ result: '28.4 BLEU, for German.' })
})

test('shows how to cite the paper, and looks it up', async () => {
  let details = { title: 'rag final', authors: null, year: null, doi: null }
  const found = { title: 'RAG', authors: 'Patrick Lewis', year: 2020, doi: '10.1/x' }
  const app = openPaper(
    [],
    {
      [`GET ${API}/details`]: () => details,
      [`POST ${API}/details/look-up`]: () => (details = found as unknown as typeof details),
      'POST /v2/papers/bibtex': () => ({ bibtex: `@misc{x, title = {${details.title}}}\n` }),
    },
    '?panel=citation',
  )
  const panel = within(await screen.findByRole('complementary', { name: 'Citation' }))
  expect(await panel.findByText('No authors yet')).toBeVisible()
  await userEvent.type(panel.getByRole('textbox'), '978-0-262-03561-3{Enter}')
  expect(await panel.findByText('Patrick Lewis')).toBeVisible()
  expect(await panel.findByText('@misc{x, title = {RAG}}')).toBeVisible()
  expect(panel.getByRole('link', { name: '10.1/x' })).toHaveAttribute(
    'href',
    'https://doi.org/10.1/x',
  )
  expect(app.callsTo(`POST ${API}/details/look-up`)[0]?.body).toEqual({
    identifier: '978-0-262-03561-3',
  })

  const user = userEvent.setup()
  await user.click(panel.getByRole('button', { name: 'Copy BibTeX' }))
  expect(await navigator.clipboard.readText()).toBe('@misc{x, title = {RAG}}\n')
})

test('highlights by itself, and keeps what it found when it is stopped', async () => {
  const run = { id: 'run', categories: ['findings'], pages: [1], created_at: '' }
  let runs: object[] = [{ ...run, status: 'complete', annotation_set_id: 'quick' }]
  let found: Highlight[] = []
  const CACHE = '/v1/auto-highlight/cache'
  const app = openPaper([], {
    [`GET ${API}/highlights`]: () => ({ colors, sets: [MINE, QUICK], highlights: found }),
    [`GET ${CACHE}/${PAPER}`]: () => runs,
    'POST /v1/auto-highlight/analyze': () => {
      runs = [{ ...run, status: 'running', progress_pct: 40 }]
      found = [highlight({ set_id: 'quick', text: 'Found so far' })]
      return { cache_id: 'run', from_cache: false, highlights_count: 0 }
    },
    [`POST ${CACHE}/entry/run/cancel`]: () => (runs = [{ ...run, status: 'cancelled' }]),
  })
  const panel = await notes()
  await userEvent.click(await panel.findByRole('button', { name: 'Auto-highlight' }))
  const form = within(panel.getByRole('form', { name: 'Auto-highlight' }))
  await userEvent.click(form.getByRole('button', { name: 'Thorough' }))
  await userEvent.click(form.getByRole('checkbox', { name: 'Methods' }))
  const pages = form.getByRole('textbox', { name: 'Pages' })
  expect(pages).toHaveValue('1-3')
  await userEvent.clear(pages)
  await userEvent.type(pages, '7')
  expect(form.getByRole('button', { name: 'Start' })).toBeDisabled()
  expect(form.getByText(/The last one is 3/)).toBeVisible()
  await userEvent.clear(pages)
  await userEvent.type(pages, '1')
  await userEvent.click(form.getByRole('button', { name: 'Start' }))

  expect(await screen.findByText('Auto-highlighting, 40%')).toBeVisible()
  expect(app.callsTo('POST /v1/auto-highlight/analyze')[0]?.body).toEqual({
    pdf_id: PAPER,
    tier: 'thorough',
    categories: ['findings', 'definitions', 'limitations'],
    pages: [1],
  })
  expect(await panel.findByRole('button', { name: 'Found so far' })).toBeVisible()

  await userEvent.click(screen.getByRole('button', { name: 'Stop' }))
  expect(await panel.findByText('Stopped. What it had found is kept.')).toBeVisible()
  expect(app.callsTo(`POST ${CACHE}/entry/run/cancel`)[0]?.query.get('keep')).toBe('true')
})
