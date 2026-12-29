import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type {
  AdminModelResponse,
  AdminSettingEntry,
  AdminUserResponse,
  DashboardUsageDay,
  FailedJobRead,
  JobsStatus,
  UpstreamModelListResponse,
} from 'api-client'
import { expect, test } from 'vitest'
import { differences } from '@/admin/AuditPage'
import { roundUp, ticks } from '@/admin/DayChart'
import { amount, asCsv, duration, utcDay } from '@/admin/format'
import { whatChanged } from '@/admin/ModelEditor'
import { readPeople, readWindow } from '@/admin/search'
import { doubtAbout } from '@/admin/upstream'
import { newInput } from '@/admin/usage'
import { read } from '@/admin/ValuesPage'
import { ada, type Call, openApp, Refusal } from '@/test/app'

const smart: AdminModelResponse = {
  id: 'm-smart',
  model_id: 'paper-smart',
  label: 'PaperSmart',
  description: 'Thinks longer.',
  provider: 'opencode',
  upstream_model: 'glm-5.3',
  fallback_model: null,
  enabled: true,
  min_tier: 'paid',
  sort_order: 1,
  is_provider_default: false,
  supports_tools: true,
  credit_multiplier: 2.5,
}
const fast: AdminModelResponse = {
  ...smart,
  id: 'm-fast',
  model_id: 'paper-fast',
  label: 'PaperFast',
  upstream_model: 'deepseek-v4-flash',
  min_tier: 'free',
  sort_order: 0,
  is_provider_default: true,
  credit_multiplier: 1,
}
const opencode: UpstreamModelListResponse = {
  provider: 'opencode',
  global_fallback: 'ox-alpha',
  models: [
    { id: 'deepseek-v4-flash' },
    { id: 'glm-5.3', format: 'messages' },
    { id: 'ox-alpha', deprecated: true },
    { id: 'shy-1', unsupported: true, format: 'none' },
  ],
}
const anthropic: UpstreamModelListResponse = {
  provider: 'anthropic',
  models: [{ id: 'claude-sonnet-5-5' }],
}
const topK: AdminSettingEntry = {
  key: 'CHAT_TOP_K',
  label: 'Passages for an answer',
  description: 'How many are looked up.',
  type: 'int',
  value: 8,
  default: 8,
  is_overridden: false,
  minimum: 1,
  maximum: 20,
}
const agent: AdminSettingEntry = {
  key: 'AGENT_CHAT_ENABLED',
  label: 'Chat that searches by itself',
  description: 'Off for everyone if off.',
  type: 'bool',
  value: true,
  default: false,
  is_overridden: true,
}
const bob: AdminUserResponse = {
  id: 'bob',
  email: 'bob@example.org',
  display_name: 'Bob',
  role: 'user',
  tier: 'free',
  created_at: '2026-01-05T12:00:00Z',
}
const adaRow: AdminUserResponse = { ...bob, id: 'ada', display_name: 'Ada', role: 'admin' }
const people = { users: [adaRow, bob], total: 2, limit: 25, offset: 0 }

const day = (date: string, change: Partial<DashboardUsageDay> = {}): DashboardUsageDay => ({
  date,
  events: 0,
  errors: 0,
  active_users: 0,
  ...change,
})
const series = [
  day('2026-01-01T00:00:00Z'),
  day('2026-01-02T00:00:00Z', {
    events: 10,
    errors: 2,
    input_tokens: 5000,
    cached_tokens: 2000,
    output_tokens: 700,
  }),
]
const slashed = {
  model: 'qwen/qwen3-max',
  provider: 'openrouter',
  key_mode: 'byok',
  requests: 4,
  errors: 1,
}

const noJobs: JobsStatus = {
  waiting: 0,
  waiting_since: null,
  running: 0,
  failed: 0,
  failed_jobs: [],
}

const server = {
  'GET /v1/auth/me': { ...ada, role: 'admin' },
  'GET /v1/admin/models': { models: [smart, fast] },
  'GET /v1/admin/upstream-models/opencode': opencode,
  'GET /v1/admin/upstream-models/anthropic': anthropic,
  'GET /v1/admin/settings': { settings: [topK, agent] },
  'GET /v1/admin/jobs': noJobs,
  'GET /v1/admin/users': people,
  'GET /v1/admin/tiers': {
    quotas: [
      { tier: 'free', feature: 'daily_credits', daily_limit: 200 },
      { tier: 'paid', feature: 'daily_credits', daily_limit: 2000 },
      { tier: 'free', feature: 'storage_mb', daily_limit: 1000 },
      { tier: 'paid', feature: 'storage_mb', daily_limit: 10_000 },
    ],
  },
  'GET /v1/admin/dashboard/overview': {
    total_users: 1234,
    signups_7d: 3,
    signups_30d: 9,
    active_users_today: 2,
    events_today: 10,
    errors_today: 2,
    tokens_in_today: null,
    tokens_out_today: 0,
  },
  'GET /v1/admin/dashboard/usage': {
    days: 7,
    series,
    features: [{ feature: 'chat', events: 10, input_tokens: 5000 }],
    growth: [],
    activity: [],
  },
  'GET /v1/admin/dashboard/models': { days: 7, models: [slashed] },
  'GET /v1/admin/dashboard/users/top': {
    days: 7,
    users: [
      { user_id: null, events: 1, total_tokens: 12 },
      { user_id: 'x', events: 1, total_tokens: 9 },
    ],
  },
}
const openAdmin = (path: string, more: Parameters<typeof openApp>[1] = {}) =>
  openApp(`/admin${path}`, { ...server, ...more })

test('numbers, days and files', () => {
  // Nothing known isn't zero.
  expect([null, 0, 1234].map(amount)).toEqual(['—', '0', '1.2K'])
  expect([null, 840, 2350].map(duration)).toEqual(['—', '840 ms', '2.4 s'])
  expect(utcDay('2026-01-02T00:00:00Z')).toBe('2 Jan')
  expect(newInput({ input_tokens: 5000, cached_tokens: 2000 })).toBe(3000)
  expect(newInput({ output_tokens: 5 })).toBeNull()

  expect([0, 1, 3, 11, 87, 1000].map(roundUp)).toEqual([2, 2, 4, 20, 100, 2000])
  expect(ticks(7)).toEqual([0, 2, 4, 6])
  expect(ticks(90)).toHaveLength(5)

  expect(
    asCsv([
      { Person: '=1+1', Calls: -2 },
      { Person: 'Ada "A", L.', Calls: null },
    ]),
  ).toBe(`Person,Calls\n'=1+1,-2\n"Ada ""A"", L.",\n`)
})

test('what gets through from the address', () => {
  expect(readWindow({ days: 30 })).toEqual({ days: 30 })
  expect(readWindow({ days: 7 })).toEqual({})
  expect(readWindow({ days: 365 })).toEqual({})
  expect(readPeople({ q: 42, page: 3 })).toEqual({ q: '42', page: 3 })
  expect(readPeople({ q: '', page: -1 })).toEqual({})
})

test('what a provider’s list tells about a model', () => {
  const about = (id: string) => doubtAbout({ provider: 'opencode', id }, { opencode })?.word
  expect(['glm-5.3', 'ox-alpha', 'shy-1', 'glm-9'].map(about)).toEqual([
    undefined,
    'Retiring',
    'Refused',
    'Not listed',
  ])
  // A list that didn't load says nothing about any model.
  expect(doubtAbout({ provider: 'opencode', id: 'glm-9' }, {})).toBeNull()
  const failed = { ...opencode, models: [], error: 'No answer' }
  expect(doubtAbout({ provider: 'opencode', id: 'glm-9' }, { opencode: failed })).toBeNull()
})

test('changes of a model, a value and in the log', () => {
  const same = {
    label: 'PaperSmart',
    description: 'Thinks longer.',
    provider: 'opencode' as const,
    upstream_model: 'glm-5.3',
    fallback_model: null,
    credit_multiplier: 2.5,
    min_tier: 'paid' as const,
    supports_tools: true,
  }
  expect(whatChanged(smart, same)).toEqual({})
  expect(whatChanged(smart, { ...same, provider: 'anthropic' })).toEqual({
    provider: 'anthropic',
    upstream_model: 'glm-5.3',
  })

  expect(['8', '', '2.5', '21', 'x'].map((text) => read(topK, text))).toEqual([
    8,
    null,
    null,
    null,
    null,
  ])
  expect(differences({ before: { a: 1, b: 'x' }, after: { a: 2, b: 'x', c: null } })).toEqual([
    { name: 'a', text: '1 → 2' },
  ])
  expect(differences({ before: { b: 'x' }, after: { b: null } })).toEqual([
    { name: 'b', text: 'x → not set' },
  ])
  expect(differences({ before: null, after: { b: 'x' } })).toEqual([{ name: 'b', text: 'x' }])
})

test('only admins get in', async () => {
  const app = openApp('/admin/models')
  expect(await screen.findByRole('heading', { name: 'All papers' })).toBeVisible()
  expect(app.address()).toBe('/')
  expect(screen.queryByRole('link', { name: 'Admin' })).toBeNull()
})

test('an admin goes from the library to the dashboard, and from there to a model', async () => {
  const user = userEvent.setup()
  const app = openApp('/', {
    ...server,
    'GET /v1/admin/dashboard/models/openrouter/qwen%2Fqwen3-max': {
      ...slashed,
      days: 30,
      error_rate: 0.25,
      series: [],
      features: [],
      key_modes: [],
    },
  })
  await user.click(await screen.findByRole('link', { name: 'Admin' }))
  expect(await screen.findByRole('heading', { name: 'Dashboard' })).toBeVisible()
  expect(await screen.findByText('1.2K')).toBeVisible()
  // The provider said nothing about today's input.
  expect(screen.getByText('Input today').nextSibling).toHaveTextContent('—')

  expect(await screen.findByRole('link', { name: 'Background work' })).toBeVisible()
  expect(screen.getByRole('link', { name: 'Someone without a name' })).toBeVisible()

  const calls = await screen.findByRole('img', { name: 'Calls. Highest on 2 Jan, with 10.' })
  expect(within(calls).getAllByTestId('bar')).toHaveLength(1)
  const numbers = await screen.findByRole('table', { name: 'Tokens', hidden: true })
  const second = within(numbers).getByRole('row', { name: /2 Jan/, hidden: true })
  expect(second).toHaveTextContent('2 Jan3K2K700')

  await user.click(screen.getByRole('button', { name: '30 days' }))
  await waitFor(() => expect(app.address()).toBe('/admin/dashboard?days=30'))
  await user.click(await screen.findByRole('link', { name: 'qwen/qwen3-max' }))
  expect(await screen.findByRole('heading', { name: 'qwen/qwen3-max' })).toBeVisible()
  expect(app.address()).toBe('/admin/dashboard/models/openrouter/qwen/qwen3-max?days=30')
  expect(await screen.findByText('25%')).toBeVisible()

  await user.click(screen.getByRole('link', { name: 'Back to the dashboard' }))
  await waitFor(() => expect(app.address()).toBe('/admin/dashboard?days=30'))
})

test('says what isn’t as usual', async () => {
  openAdmin('/tiers', {
    'GET /v1/admin/models': { models: [{ ...smart, enabled: false }, fast] },
  })
  const list = await screen.findByRole('complementary', { name: 'Not as usual' })
  expect(list).toHaveTextContent('Changed settings: AGENT_CHAT_ENABLED')
  await waitFor(() => expect(list).toHaveTextContent('Models that are off: PaperSmart'))
  await waitFor(() => expect(list).toHaveTextContent('OpenCode is going to stop serving'))
})

test('moving a model to Claude keeps the old one for when Claude can’t answer', async () => {
  const user = userEvent.setup()
  const app = openAdmin('/models', { 'PATCH /v1/admin/models/m-smart': smart })
  await user.click(await screen.findByRole('button', { name: 'Change PaperSmart' }))
  const dialog = within(screen.getByRole('dialog', { name: 'Change PaperSmart' }))
  expect(
    dialog.getByText('Paperstack talks to it in Anthropic’s Messages format.'),
  ).toBeVisible()
  expect(dialog.getAllByRole('option', { name: 'shy-1 (refused)' })[0]).toBeDisabled()

  await user.selectOptions(dialog.getByLabelText('Answered by'), 'claude-sonnet-5-5')
  expect(dialog.getByLabelText('If it can’t answer')).toHaveValue('opencode glm-5.3')
  await user.click(dialog.getByRole('button', { name: 'Save' }))

  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(app.callsTo('PATCH /v1/admin/models/m-smart').map(({ body }) => body)).toEqual([
    {
      provider: 'anthropic',
      upstream_model: 'claude-sonnet-5-5',
      fallback_model: 'glm-5.3',
    },
  ])
})

test('adding a model that isn’t on the list, and what the server says against it', async () => {
  const user = userEvent.setup()
  const app = openAdmin('/models', {
    'POST /v1/admin/models': new Refusal(409, 'Model ‘paper-ultra’ already exists'),
  })
  await user.click(await screen.findByRole('button', { name: 'Add a model' }))
  const dialog = within(screen.getByRole('dialog', { name: 'Add a model' }))
  await user.type(dialog.getByLabelText('Id'), 'paper-ultra')
  await user.type(dialog.getByLabelText('Name'), 'PaperUltra')
  const [other] = dialog.getAllByRole('option', { name: 'Type the id of another one' })
  if (!other) throw new Error('No way to type an id')
  await user.selectOptions(dialog.getByLabelText('Answered by'), other)
  expect(dialog.getByRole('button', { name: 'Add' })).toBeDisabled()
  await user.type(dialog.getByLabelText('Id at Claude'), 'claude-next')
  expect(dialog.getByText(/Claude doesn’t list this model/)).toBeVisible()
  await user.click(dialog.getByRole('button', { name: 'Add' }))

  expect(await dialog.findByText('Model ‘paper-ultra’ already exists')).toBeVisible()
  expect(app.callsTo('POST /v1/admin/models')[0]?.body).toMatchObject({
    model_id: 'paper-ultra',
    provider: 'anthropic',
    upstream_model: 'claude-next',
    fallback_model: null,
    sort_order: 2,
  })
})

test('the order of the models, and turning one off', async () => {
  const user = userEvent.setup()
  const app = openAdmin('/models', {
    'PATCH /v1/admin/models/reorder': { models: [] },
    'PATCH /v1/admin/models/m-fast': fast,
  })
  await user.click(await screen.findByRole('button', { name: 'Move PaperFast down' }))
  expect(app.callsTo('PATCH /v1/admin/models/reorder')[0]?.body).toEqual({
    ordered_ids: ['m-smart', 'm-fast'],
  })
  expect(screen.getByRole('button', { name: 'Move PaperFast up' })).toBeDisabled()
  await user.click(screen.getByRole('checkbox', { name: 'PaperFast can be picked' }))
  await waitFor(() =>
    expect(app.callsTo('PATCH /v1/admin/models/m-fast')[0]?.body).toEqual({ enabled: false }),
  )
})

test('changing what a tier gets', async () => {
  const user = userEvent.setup()
  const app = openAdmin('/tiers', { 'PATCH /v1/admin/tiers': { quotas: [] } })
  const free = within(await screen.findByRole('group', { name: 'Free accounts' }))
  const credits = free.getByLabelText('Credits per day')
  await user.clear(credits)
  expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  await user.type(credits, '200')
  expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  await user.type(free.getByLabelText('Storage in MB'), '0')
  await user.click(screen.getByLabelText('No limit on credits for paid accounts'))
  await user.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Saved')).toBeVisible()
  expect(app.callsTo('PATCH /v1/admin/tiers')[0]?.body).toEqual({
    quotas: [
      { tier: 'free', feature: 'storage_mb', daily_limit: 10_000 },
      { tier: 'paid', feature: 'daily_credits', daily_limit: -1 },
    ],
  })
})

test('finding someone, and asking before making them an admin', async () => {
  const user = userEvent.setup()
  const app = openAdmin('/users', {
    'GET /v1/admin/users': ({ query }: Call) =>
      query.get('q') === 'bob' ? { ...people, users: [bob], total: 1 } : people,
    'PATCH /v1/admin/users/bob': bob,
  })
  expect(await screen.findByRole('link', { name: 'Ada' })).toBeVisible()
  // Nobody can take their own rights away, so there is no button for it.
  expect(screen.queryByRole('button', { name: 'Change the role of Ada' })).toBeNull()

  await user.type(screen.getByRole('searchbox'), 'bob')
  await waitFor(() => expect(app.address()).toBe('/admin/users?q=bob'))
  await waitFor(() => expect(screen.queryByRole('link', { name: 'Ada' })).toBeNull())

  await user.selectOptions(screen.getByLabelText('Tier of Bob'), 'Paid')
  await user.click(screen.getByRole('button', { name: 'Change the role of Bob' }))
  expect(app.callsTo('PATCH /v1/admin/users/bob')).toHaveLength(1)
  const dialog = within(screen.getByRole('dialog', { name: 'Make Bob an admin?' }))
  await user.click(dialog.getByRole('button', { name: 'Make admin' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(app.callsTo('PATCH /v1/admin/users/bob').map(({ body }) => body)).toEqual([
    { tier: 'paid' },
    { role: 'admin' },
  ])
})

test('changing and resetting a setting', async () => {
  const user = userEvent.setup()
  const app = openAdmin('/settings', { 'PATCH /v1/admin/settings': { settings: [] } })
  const field = await screen.findByLabelText('Passages for an answer')
  const save = screen.getByRole('button', { name: 'Save' })
  // An empty field isn't a 0.
  await user.clear(field)
  expect(field).toBeInvalid()
  expect(save).toBeDisabled()
  await user.type(field, '12')
  await user.click(save)
  await user.click(
    await screen.findByRole('button', { name: 'Reset Chat that searches by itself' }),
  )
  await waitFor(() =>
    expect(app.callsTo('PATCH /v1/admin/settings').map(({ body }) => body)).toEqual([
      { values: { CHAT_TOP_K: 12 } },
      { values: { AGENT_CHAT_ENABLED: null } },
    ]),
  )
})

test('the log goes on over several pages', async () => {
  const user = userEvent.setup()
  const entry = {
    id: 'e1',
    actor_email: 'ada@example.org',
    action: 'user.update',
    target_type: 'user',
    target_id: 'bob',
    before: { role: 'user', tier: 'free' },
    after: { role: 'user', tier: 'paid' },
    created_at: '2026-01-02T09:30:00Z',
  }
  const app = openAdmin('/audit', {
    'GET /v1/admin/audit': { entries: [entry], total: 30, limit: 25, offset: 0 },
  })
  expect(await screen.findByText('Changed an account')).toBeVisible()
  expect(screen.getByText('tier: free → paid')).toBeVisible()
  await user.click(screen.getByRole('link', { name: 'Older changes' }))
  await waitFor(() => expect(app.address()).toBe('/admin/audit?page=2'))
  expect(await screen.findByText('26 to 30 of 30')).toBeVisible()
  expect(app.callsTo('GET /v1/admin/audit').at(-1)?.query.get('offset')).toBe('25')
  expect(screen.queryByRole('link', { name: 'Older changes' })).toBeNull()
})

test('copying older papers', async () => {
  const user = userEvent.setup()
  const files = { configured: true, stored: 4, remaining: 7, active: 0, problems: [] }
  const app = openAdmin('/files', {
    'GET /v1/admin/files': files,
    'POST /v1/admin/files/copy': { ...files, active: 7 },
  })
  await user.click(await screen.findByRole('button', { name: 'Copy only mine' }))
  expect(await screen.findByRole('button', { name: 'Stop' })).toBeVisible()
  expect(app.callsTo('POST /v1/admin/files/copy')[0]?.body).toEqual({ scope: 'mine' })
})

test('jobs that failed: why, trying again and removing', async () => {
  const user = userEvent.setup()
  const summary: FailedJobRead = {
    id: 7,
    kind: 'summarize_pdf',
    username: 'ada',
    failed_at: '2026-01-02T09:30:00Z',
    error: 'ConnectionError: the database is restarting',
    traceback: 'File "summary_service.py", line 3',
    can_be_removed: true,
  }
  const account: FailedJobRead = {
    ...summary,
    id: 8,
    kind: 'delete_account',
    username: null,
    error: null,
    traceback: null,
    can_be_removed: false,
  }
  const app = openAdmin('/jobs', {
    'GET /v1/admin/jobs': { ...noJobs, failed: 2, failed_jobs: [summary, account] },
    'POST /v1/admin/jobs/8/retry': { ...noJobs, waiting: 1, failed: 1, failed_jobs: [summary] },
    'DELETE /v1/admin/jobs/7': new Refusal(404, 'This job isn’t in the list any more.'),
  })
  const strip = await screen.findByRole('complementary', { name: 'Not as usual' })
  await waitFor(() => expect(strip).toHaveTextContent('Jobs in the background that failed: 2'))

  expect(await screen.findByText('For @ada')).toBeVisible()
  expect(screen.getByText('ConnectionError: the database is restarting')).toBeVisible()
  await user.click(screen.getByText('Where it went wrong', { selector: 'summary' }))
  expect(screen.getByText('File "summary_service.py", line 3')).toBeVisible()
  // Someone asked for the other one, so it can only be tried again.
  expect(screen.getByText('For an account that was deleted')).toBeVisible()
  expect(screen.getAllByRole('button', { name: /^Remove/ })).toHaveLength(1)

  await user.click(screen.getByRole('button', { name: 'Try again: Delete an account' }))
  await waitFor(() => expect(screen.queryByText('Delete an account')).toBeNull())
  await user.click(screen.getByRole('button', { name: /^Remove from the list/ }))
  expect(await screen.findByText('This job isn’t in the list any more.')).toBeVisible()
  expect(app.callsTo('GET /v1/admin/jobs').length).toBeGreaterThan(1)
})
