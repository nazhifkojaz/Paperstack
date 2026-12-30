import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Paper } from 'api-client'
import { expect, test, vi } from 'vitest'
import { asTree, withInner } from '@/library/collections'
import { authorLine, readingPlace } from '@/library/papers'
import { readPaperSearch } from '@/library/search'
import { library, openApp, page, paper, Refusal } from '@/test/app'

const RAG = '11111111-1111-4111-8111-111111111111'
const EVAL = '22222222-2222-4222-8222-222222222222'
const collections = [
  { id: RAG, name: 'RAG', parent_id: null, papers: 7 },
  { id: EVAL, name: 'Evaluation', parent_id: RAG, papers: 0 },
]
const other = paper({
  id: '00000000-0000-4000-8000-000000000002',
  title: 'Self-RAG',
  collections: [RAG],
})
const rag = {
  [`GET /v2/collections/${RAG}`]: { id: RAG, name: 'RAG', papers: [paper()] },
}

const select = (title: string) => screen.findByRole('button', { name: `Select ${title}` })

// --- small rules -------------------------------------------------------------

test('an address only keeps what makes sense', () => {
  expect(
    readPaperSearch({ show: 'reading', sort: 'year', reverse: true, view: 'list', q: 2017 }),
  ).toEqual({ show: 'reading', sort: 'year', reverse: true, view: 'list', q: '2017' })
  expect(
    readPaperSearch({ show: 'all', sort: 'x', reverse: 'yes', view: 'cards', q: '' }),
  ).toEqual({})
})

test('what a card says about authors and reading', () => {
  expect(authorLine(paper())).toBe('Lewis, Perez, Piktus and 9 others')
  expect(authorLine(paper({ author_count: 4 }))).toBe('Lewis, Perez, Piktus and 1 other')
  expect(authorLine(paper({ author_count: 3 }))).toBe('Lewis, Perez, Piktus')
  const place = (last_page: number | null, pages: number | null) =>
    readingPlace(paper({ last_page, pages }))
  expect(place(null, 19)).toBe('unread, 19 pp.')
  expect(place(null, null)).toBe('unread')
  expect(place(6, 19)).toBe('at p. 6 of 19')
  expect(place(6, null)).toBe('at p. 6')
  expect(place(19, 19)).toBe('read, 19 pp.')
})

test('collections are shown below the one they are in', () => {
  const lost = { id: 'x', name: 'Lost', parent_id: 'gone', papers: 0 }
  expect(
    asTree([...collections.toReversed(), lost]).map(({ name, depth }) => [name, depth]),
  ).toEqual([
    ['RAG', 0],
    ['Evaluation', 1],
    ['Lost', 0],
  ])
  expect(withInner(collections, RAG)).toEqual([RAG, EVAL])
})

// --- looking around ----------------------------------------------------------

test('shows papers as cards, and what is wrong with them', async () => {
  openApp('/', {
    'GET /v2/papers': page(
      paper({ highlights: [{ color: 'findings', count: 5 }] }),
      paper({ id: '2', title: 'Scan', state: 'failed', problem: 'no_text', last_page: null }),
      paper({ id: '3', title: 'New', state: 'working', pages: null, key: null }),
    ),
  })
  const link = await screen.findByRole('link', { name: 'Retrieval-Augmented Generation' })
  expect(link).toHaveAttribute('href', '/papers/00000000-0000-4000-8000-000000000001?page=6')
  expect(screen.getByText('Pairs a text generator with a searchable index.')).toBeVisible()
  expect(screen.getByRole('img', { name: '5 highlights' })).toBeVisible()
  expect(screen.getByText(/This scan has no text/)).toBeVisible()
  expect(screen.getByText(/Finding its title and authors/)).toBeVisible()
  expect(await screen.findByText('62 of 100 left')).toBeVisible()
})

test.each(['/', '/?view=list'])('says why a paper can’t be searched (%s)', async (address) => {
  const app = openApp(address, {
    'GET /v2/papers': page(
      paper({ id: '2', title: 'Bank letter', state: 'failed', problem: 'locked' }),
      paper({ id: '3', title: 'Broken', state: 'failed', problem: 'other' }),
    ),
    'POST /v1/pdfs/3/reindex': {},
  })
  expect(await screen.findByText(/locked with a password/)).toBeVisible()
  expect(screen.getByText('Reading it for search didn’t work.')).toBeVisible()
  await userEvent.click(screen.getByRole('button', { name: 'Try again' })) // only for one
  expect(app.callsTo('POST /v1/pdfs/3/reindex')).toHaveLength(1)
})

test('filters, sorting and the view live in the address', async () => {
  const user = userEvent.setup()
  const app = openApp('/', { 'GET /v2/library': library({ collections }), ...rag })
  await user.click(await screen.findByRole('button', { name: 'Unread' }))
  await user.selectOptions(screen.getByLabelText('Sort'), 'Title, A to Z')
  await user.click(screen.getByRole('button', { name: 'List' }))
  expect(app.address()).toBe('/?show=unread&sort=title&view=list')
  await waitFor(() => {
    const last = app.callsTo('GET /v2/papers').at(-1)?.query
    expect(last?.get('show')).toBe('unread')
    expect(last?.get('sort')).toBe('title')
  })

  const heading = await screen.findByRole('columnheader', { name: /Paper/ })
  expect(heading).toHaveAttribute('aria-sort', 'ascending')
  await user.click(within(heading).getByRole('button'))
  await waitFor(() => expect(heading).toHaveAttribute('aria-sort', 'descending'))

  // Another shelf keeps the order and the view, but not the filter.
  await user.click(screen.getByRole('link', { name: /^RAG/ }))
  expect(await screen.findByRole('heading', { name: 'RAG' })).toBeVisible()
  expect(app.address()).toBe(`/collections/${RAG}?view=list&sort=title&reverse=true`)
})

test('shows more papers on request', async () => {
  const user = userEvent.setup()
  const app = openApp('/', {
    'GET /v2/papers': ({ query }: { query: URLSearchParams }) => ({
      total: 2,
      papers: [query.get('offset') === '0' ? paper() : other],
    }),
  })
  await user.click(await screen.findByRole('button', { name: 'Show the next 1 of 2' }))
  expect(await screen.findByRole('link', { name: 'Self-RAG' })).toHaveFocus()
  expect(app.callsTo('GET /v2/papers').at(-1)?.query.get('offset')).toBe('1')
  expect(screen.queryByRole('button', { name: /Show the next/ })).toBeNull()
})

test('searches in titles and inside papers, after a pause in typing', async () => {
  const user = userEvent.setup()
  const app = openApp('/', {
    'GET /v2/papers': ({ query }: { query: URLSearchParams }) =>
      query.has('q') ? page() : page(paper()),
    'GET /v2/passages': [
      {
        paper_id: other.id,
        key: 'asai2023',
        title: 'Self-RAG',
        page: 4,
        parts: [
          { text: 'more factual ', match: false },
          { text: 'language', match: true },
        ],
      },
    ],
  })
  await user.type(await screen.findByRole('searchbox'), 'language ')
  const match = await screen.findByText('language')
  expect(match.closest('a')).toHaveAttribute('href', `/papers/${other.id}?page=4`)
  expect(match.tagName).toBe('MARK')
  expect(app.address()).toBe('/?q=language')
  expect(app.callsTo('GET /v2/passages')).toHaveLength(1)
  expect(await screen.findByText(/No title or author matches that/)).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Passages in the text' })).toBeNull()

  app.history.back()
  await waitFor(() => expect(screen.getByRole('searchbox')).toHaveValue(''))
  expect(await screen.findByText('Retrieval-Augmented Generation')).toBeVisible()
})

test('shows papers that match before the passages, and leads past them', async () => {
  const user = userEvent.setup()
  const parts = [{ text: 'retrieval', match: true }]
  openApp('/?q=retrieval', {
    'GET /v2/papers': page(paper()),
    'GET /v2/passages': [
      { paper_id: other.id, key: 'asai2023', title: 'Self-RAG', page: 4, parts },
    ],
  })
  const passages = await screen.findByRole('heading', { name: 'Inside your papers' })
  const title = screen.getByRole('link', { name: 'Retrieval-Augmented Generation' })
  expect(title.compareDocumentPosition(passages)).toBe(Node.DOCUMENT_POSITION_FOLLOWING)

  await user.click(screen.getByRole('button', { name: 'Passages in the text' }))
  expect(passages).toHaveFocus()
})

test('says when papers could not be loaded', async () => {
  const user = userEvent.setup()
  let works = false
  openApp('/', {
    'GET /v2/papers': () => (works ? page(paper()) : new Refusal(400, 'Not now.')),
  })
  expect(await screen.findByRole('alert')).toHaveTextContent('Not now.')
  works = true
  await user.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByText('Retrieval-Augmented Generation')).toBeVisible()
})

test('looks again while a paper is being read', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  try {
    let state: Paper['state'] = 'working'
    const app = openApp('/', { 'GET /v2/papers': () => page(paper({ state })) })
    await screen.findByText(/Reading it for search/)
    state = 'ready'
    await vi.advanceTimersByTimeAsync(3100)
    expect(await screen.findByText(/Pairs a text generator/)).toBeVisible()
    const looked = app.callsTo('GET /v2/papers').length
    await vi.advanceTimersByTimeAsync(10_000)
    expect(app.callsTo('GET /v2/papers')).toHaveLength(looked)
  } finally {
    vi.useRealTimers()
  }
})

// --- adding ------------------------------------------------------------------

const pdf = (name: string) => new File(['%PDF-1.7'], name, { type: 'application/pdf' })

test('an empty library invites to add the first paper', async () => {
  const user = userEvent.setup()
  let papers: Paper[] = []
  const app = openApp('/', {
    'GET /v2/library': () => library({ papers: papers.length }),
    'GET /v2/papers': () => page(...papers),
    'POST /v2/papers': () => {
      papers = [paper()]
      return { paper: papers[0], is_new: true }
    },
  })
  await screen.findByRole('heading', { name: 'Drop a PDF anywhere on this page' })
  await user.upload(screen.getByTestId('files'), pdf('rag.pdf'))
  expect(await screen.findByRole('heading', { name: 'All papers' })).toBeVisible()
  expect(screen.getByText('Finished adding')).toBeVisible()
  expect(app.callsTo('POST /v2/papers')).toHaveLength(1)
})

test('drops files one after the other, and says what became of each', async () => {
  const answers = [
    { paper: paper({ title: 'First' }), is_new: true },
    { paper: paper({ title: 'Second' }), is_new: false },
    new Refusal(422, 'This file isn’t a PDF.'),
  ]
  let sending = 0
  openApp('/', {
    'POST /v2/papers': async () => {
      expect(++sending).toBe(1)
      await new Promise((done) => setTimeout(done, 5))
      sending--
      return answers.shift()
    },
  })
  await screen.findByRole('heading', { name: 'All papers' })
  const files = [pdf('1.pdf'), new File(['x'], 'notes.txt'), pdf('2.pdf'), pdf('broken.pdf')]
  const dataTransfer = { types: ['Files'], files }
  fireEvent.dragEnter(document.body, { dataTransfer })
  expect(screen.getByText('Drop to add to your library')).toBeVisible()
  fireEvent.drop(document.body, { dataTransfer })
  expect(screen.queryByText('Drop to add to your library')).toBeNull()

  await screen.findByText('Finished, but 2 of 4 weren’t added')
  const list = within(screen.getByRole('region', { name: 'Papers being added' }))
  expect(list.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
    'notes.txtThis file isn’t a PDF.',
    'broken.pdfThis file isn’t a PDF.',
    'Firstadded',
    'Secondwas in your library already',
  ])
})

test('the browser doesn’t open a file that is dropped where nothing takes it', async () => {
  openApp('/papers/x', { 'GET /v2/papers/x': new Refusal(422) })
  await screen.findByRole('heading', { name: 'There is nothing here' })
  // False means that the browser was told not to do what it does with files.
  expect(fireEvent.drop(document.body, { dataTransfer: { types: ['Files'] } })).toBe(false)
  expect(fireEvent.drop(document.body, { dataTransfer: { types: ['text/plain'] } })).toBe(true)
})

test('goes on adding while someone opens a paper', async () => {
  const user = userEvent.setup()
  const app = openApp('/', {
    'POST /v2/papers': async () => {
      await new Promise((done) => setTimeout(done, 30))
      return { paper: paper({ title: 'Dropped' }), is_new: true }
    },
    [`GET /v2/papers/${paper().id}`]: new Refusal(404, 'Paper not found'),
  })
  await screen.findByRole('heading', { name: 'All papers' })
  const dataTransfer = { types: ['Files'], files: [pdf('1.pdf'), pdf('2.pdf'), pdf('3.pdf')] }
  fireEvent.drop(document.body, { dataTransfer })
  await user.click(screen.getByRole('link', { name: 'Retrieval-Augmented Generation' }))
  await screen.findByRole('heading', { name: 'There is nothing here' })
  await waitFor(() => expect(app.callsTo('POST /v2/papers')).toHaveLength(3))

  await user.click(screen.getByRole('button', { name: 'Go back' }))
  expect(await screen.findByText('Finished adding')).toBeVisible()
  expect(screen.getAllByText('Dropped')).toHaveLength(3)
})

test('adds a link to the collection that is open', async () => {
  const user = userEvent.setup()
  const app = openApp(`/collections/${RAG}`, {
    'GET /v2/library': library({ collections }),
    ...rag,
    'POST /v2/papers/from-address': new Refusal(422, 'No free PDF found there.'),
  })
  await user.click(await screen.findByRole('button', { name: 'Add a paper' }))
  await user.type(screen.getByLabelText(/paste a link/), ' 2005.11401 {Enter}')
  expect(await screen.findByText('No free PDF found there.')).toBeVisible()
  expect(app.callsTo('POST /v2/papers/from-address')[0]?.body).toEqual({
    address: '2005.11401',
    collection_id: RAG,
  })
})

// --- changing ----------------------------------------------------------------

test('puts chosen papers in collections and takes them out', async () => {
  const user = userEvent.setup()
  const app = openApp('/', {
    'GET /v2/library': library({ collections }),
    'GET /v2/papers': page(paper(), other),
    'POST /v2/papers/collections': undefined,
  })
  await user.click(await select('Retrieval-Augmented Generation'))
  await user.click(await select('Self-RAG'))
  expect(screen.getByText('2 papers')).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Edit details' })).toBeNull()

  await user.click(screen.getByRole('button', { name: 'Add to collection' }))
  const rag = screen.getByRole('checkbox', { name: 'RAG' })
  expect(rag).toBePartiallyChecked() // only one of the two is in it
  await user.click(rag) // all of them
  await user.click(rag) // none of them
  await user.click(screen.getByRole('checkbox', { name: 'Evaluation' }))
  await user.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(app.callsTo('POST /v2/papers/collections')[0]?.body).toEqual({
    paper_ids: [paper().id, other.id],
    add_to: [EVAL],
    remove_from: [RAG],
  })
})

test('deletes only after asking', async () => {
  const user = userEvent.setup()
  const app = openApp('/', { 'POST /v2/papers/delete': { deleted: 1, failed: 0 } })
  await user.click(await select('Retrieval-Augmented Generation'))
  await user.click(screen.getByRole('button', { name: 'Delete' }))
  const dialog = within(screen.getByRole('dialog', { name: 'Delete 1 paper?' }))
  expect(app.callsTo('POST /v2/papers/delete')).toHaveLength(0)
  await user.click(dialog.getByRole('button', { name: 'Delete' }))
  await waitFor(() =>
    expect(screen.queryByRole('region', { name: 'Selected papers' })).toBeNull(),
  )
  expect(app.callsTo('POST /v2/papers/delete')[0]?.body).toEqual({ paper_ids: [paper().id] })
  expect(screen.getByRole('main')).toHaveFocus()

  // The next paper someone picks must not be asked about right away.
  await user.click(await select('Retrieval-Augmented Generation'))
  expect(screen.getByRole('region', { name: 'Selected papers' })).toBeVisible()
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('says when some papers could not be deleted', async () => {
  const user = userEvent.setup()
  openApp('/', { 'POST /v2/papers/delete': { deleted: 0, failed: 1 } })
  await user.click(await select('Retrieval-Augmented Generation'))
  await user.click(screen.getByRole('button', { name: 'Delete' }))
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }))
  expect(await screen.findByText(/1 paper couldn’t be deleted/)).toBeVisible()
})

test('corrects the details of a paper', async () => {
  const user = userEvent.setup()
  const path = `/v2/papers/${paper().id}/details`
  const app = openApp('/', {
    [`GET ${path}`]: { title: 'rag final', authors: null, year: null, doi: null },
    [`POST ${path}/look-up`]: {
      title: 'RAG',
      authors: 'Patrick Lewis',
      year: 2020,
      doi: '10.1/x',
    },
    [`PUT ${path}`]: { title: 'RAG' },
  })
  await user.click(await select('Retrieval-Augmented Generation'))
  await user.click(screen.getByRole('button', { name: 'Edit details' }))
  await user.type(await screen.findByLabelText('DOI'), '10.1/x')
  await user.click(screen.getByRole('button', { name: 'Fill in from DOI' }))
  await waitFor(() => expect(screen.getByLabelText('Title')).toHaveValue('RAG'))
  await user.clear(screen.getByLabelText('Year'))
  await user.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(app.callsTo(`PUT ${path}`)[0]?.body).toEqual({
    title: 'RAG',
    authors: 'Patrick Lewis',
    year: null,
    doi: '10.1/x',
  })
})

test('changes the order of collections', async () => {
  const user = userEvent.setup()
  const [A, B, C] = ['a', 'b', 'c'].map((letter) => RAG.replaceAll('1', letter))
  const row = [A, B, C].map((id, index) => ({
    id: id ?? '',
    name: 'ABC'.charAt(index),
    parent_id: null,
    papers: 0,
  }))
  const app = openApp(`/collections/${B}`, {
    'GET /v2/library': library({ collections: row }),
    [`GET /v2/collections/${B}`]: { id: B, name: 'B', papers: [] },
    [`PATCH /v1/collections/${B}`]: {},
    'PUT /v2/library/order': undefined,
  })
  await user.click(await screen.findByRole('button', { name: 'Change' }))
  const place = screen.getByLabelText('Place')
  expect(place).toHaveDisplayValue('After A')
  await user.selectOptions(place, 'After C')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  await user.click(screen.getByRole('button', { name: 'Change' }))
  await user.selectOptions(screen.getByLabelText('Place'), 'First')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(app.callsTo('PUT /v2/library/order')).toHaveLength(2))
  const sent = app.callsTo('PUT /v2/library/order').map(({ body }) => body)
  expect(sent).toEqual([{ collection_ids: [A, C, B] }, { collection_ids: [B, A, C] }])

  // Another name alone doesn't touch the order.
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  await user.click(screen.getByRole('button', { name: 'Change' }))
  await user.type(screen.getByLabelText('Name'), '!')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(app.callsTo('PUT /v2/library/order')).toHaveLength(2)
})

test('makes, moves and deletes collections', async () => {
  const user = userEvent.setup()
  const app = openApp('/', {
    'GET /v2/library': library({ collections }),
    ...rag,
    'POST /v1/collections': collections[0],
    [`PATCH /v1/collections/${RAG}`]: collections[0],
    [`DELETE /v1/collections/${RAG}`]: {},
  })
  await user.click(await screen.findByRole('button', { name: 'New collection' }))
  await user.type(screen.getByLabelText('Name'), ' Thesis ')
  await user.selectOptions(screen.getByLabelText('Inside'), RAG)
  await user.click(screen.getByRole('button', { name: 'Create' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(app.callsTo('POST /v1/collections')[0]?.body).toEqual({
    name: 'Thesis',
    parent_id: RAG,
    position: 2,
  })

  await user.click(screen.getByRole('link', { name: /^RAG/ }))
  await user.click(await screen.findByRole('button', { name: 'Change' }))
  expect(screen.queryByLabelText('Inside')).toBeNull() // only itself and what is in it
  await user.type(screen.getByLabelText('Name'), '!')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())

  await user.click(screen.getByRole('button', { name: 'Delete collection' }))
  const dialog = within(screen.getByRole('dialog', { name: 'Delete “RAG”?' }))
  expect(dialog.getByText(/library, and so does the collection inside it/)).toBeVisible()
  await user.click(dialog.getByRole('button', { name: 'Delete collection' }))
  await waitFor(() => expect(app.address()).toBe('/'))
})
