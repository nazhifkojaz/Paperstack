import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Highlight, HighlightList, NewHighlight } from 'api-client'
import { beforeEach, expect, test, vi } from 'vitest'
import type { Heading } from '@/reader/pdf/openPdf'
import { readPageText } from '@/reader/pdf/pageText'
import type { ViewState } from '@/reader/pdf/PaperView'
import { readable, type SelectedText } from '@/reader/pdf/selection'
import { type Call, openApp, page, paper, Refusal } from '@/test/app'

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

test('selected text reads like it was typed', () => {
  expect(readable('A state-of-\nthe-art \uFB01nding, consid-\nered\nby many')).toBe(
    'A state-of-the-art finding, considered by many',
  )
})
