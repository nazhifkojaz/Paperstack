import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ApiKeyResponse, SourceGroup, UserResponse } from 'api-client'
import { expect, test } from 'vitest'
import { deviceName, fullDay, lastUsed } from '@/settings/devices'
import { matching } from '@/settings/models'
import { readSettingsSearch } from '@/settings/search'
import { asSize } from '@/settings/UsageSection'
import { ada, type Call, openApp, Refusal } from '@/test/app'

const LINUX =
  'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0 Safari/537.36'
const IPHONE =
  'Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) AppleWebKit/605.1 (KHTML, like Gecko) Version/19.0 Mobile/15E148 Safari/604.1'

const ours: SourceGroup = {
  source: 'paperstack',
  connected: true,
  model_count: 2,
  models: [
    {
      id: 'paper-fast',
      label: 'PaperFast',
      description: 'Quick answers.',
      credit_multiplier: 1,
    },
    { id: 'paper-smart', label: 'PaperSmart', credit_multiplier: 2.5, paid_only: true },
  ],
}
const go: SourceGroup = {
  source: 'opencode-go',
  connected: true,
  model_count: 40,
  models: [
    { id: 'qwen3-max' },
    ...Array.from({ length: 39 }, (_, n) => ({ id: `model-${n}` })),
  ],
}
const zen: SourceGroup = {
  source: 'opencode-zen',
  connected: false,
  model_count: 51,
  models: [],
}
const key: ApiKeyResponse = {
  provider: 'opencode',
  key_preview: '••••ab12',
  plans: ['go'],
  created_at: '2026-01-01T00:00:00Z',
}
const session = {
  id: 's1',
  device: LINUX,
  created_at: '2026-01-01T00:00:00Z',
  last_seen_at: '2026-01-02T00:00:00Z',
  current: true,
}

const server = {
  'GET /v1/settings/model-sources': { sources: [ours, go, zen] },
  'GET /v1/settings/api-keys': { keys: [key] },
  'GET /v2/account': {
    logins: [{ provider: 'github', email: 'ada@example.org' }],
    files: 12,
    bytes: 84_200_000,
    bytes_limit: 1_000_000_000,
  },
  'GET /v2/auth/sessions': [session, { ...session, id: 's2', device: IPHONE, current: false }],
}

const section = async (name: string) => within(await screen.findByRole('region', { name }))

test('what a browser is called, and when it was used', () => {
  expect(deviceName(LINUX)).toBe('Chrome on Linux')
  expect(deviceName(IPHONE)).toBe('Safari on an iPhone')
  expect(deviceName('curl/8.0')).toBe('Unknown browser')
  const now = new Date(2026, 0, 15, 9)
  const used = (day: number, hour: number) =>
    lastUsed(new Date(2026, 0, day, hour).toISOString(), now)
  expect(used(15, 1)).toBe('Last used today')
  expect(used(14, 1)).toBe('Last used yesterday')
  expect(used(3, 1)).toBe('Last used on 3 January')
  expect(fullDay('2027-01-06T12:00:00Z')).toBe('6 January 2027')
})

test('sizes, searching for models and the address', () => {
  expect([0, 5, 84_200_000, 3.21e9].map(asSize)).toEqual(['0 MB', '1 MB', '84 MB', '3.2 GB'])
  expect(matching(go.models, 'max qwen').map(({ id }) => id)).toEqual(['qwen3-max'])
  expect(readSettingsSearch({ connect: 'opencode' })).toEqual({ connect: 'opencode' })
  expect(readSettingsSearch({ connect: 'https://example.org' })).toEqual({})
})

test('changes the profile', async () => {
  const user = userEvent.setup()
  const app = openApp('/settings', {
    ...server,
    'PATCH /v1/profile': ({ body }: Call) => ({ ...ada, ...(body as Partial<UserResponse>) }),
  })
  const card = await section('Your card')
  const save = card.getByRole('button', { name: 'Save' })
  expect(save).toBeDisabled()

  await user.clear(card.getByLabelText('Name'))
  await user.type(card.getByLabelText('Research interests'), 'engines, , poetry')
  await user.click(save)

  expect(await card.findByText('Saved')).toBeVisible()
  expect(save).toBeDisabled()
  expect(app.callsTo('PATCH /v1/profile')[0]?.body).toEqual({
    display_name: '',
    affiliation: '',
    research_interests: ['engines', 'poetry'],
  })
})

test('picks a model from every source', async () => {
  const user = userEvent.setup()
  const saved = { source: 'opencode-go', model: 'qwen3-max', label: 'qwen3-max' }
  const picks = { source: 'paperstack', model: 'paper-fast', label: 'PaperFast' }
  const app = openApp('/settings', {
    ...server,
    'PATCH /v1/settings/llm-preferences': { conversation: saved, analysis: picks },
  })
  const models = await section('Models')
  await user.click(
    await models.findByRole('button', { name: 'Change the model for chat and explain' }),
  )

  const dialog = within(screen.getByRole('dialog', { name: 'Model for chat and explain' }))
  expect(await dialog.findByRole('button', { name: /^PaperFast 1× credits/ })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  expect(dialog.getByRole('button', { name: /^PaperSmart Paid plan only/ })).toBeDisabled()
  expect(dialog.getByText(/^10 more\./)).toBeVisible()
  expect(dialog.getByText(/^Your OpenCode key doesn’t include OpenCode Zen/)).toBeVisible()
  expect(dialog.getByRole('link', { name: 'Check it again in Settings' })).toHaveAttribute(
    'href',
    '/settings#keys',
  )

  await user.type(dialog.getByLabelText('Find a model'), 'qwen max')
  expect(dialog.getAllByText('Nothing like that here.')).toHaveLength(1)
  await user.click(dialog.getByRole('button', { name: /qwen3-max/ }))

  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(models.getByText('qwen3-max')).toBeVisible()
  expect(models.getByText(/Included in your OpenCode Go plan/)).toBeVisible()
  expect(app.callsTo('PATCH /v1/settings/llm-preferences')[0]?.body).toEqual({
    conversation: { source: 'opencode-go', model: 'qwen3-max' },
  })
})

test('goes from the models to connecting a key', async () => {
  const user = userEvent.setup()
  openApp('/settings', {
    ...server,
    'GET /v1/settings/model-sources': { sources: [ours, zen] },
    'GET /v1/settings/api-keys': { keys: [] },
  })
  const models = await section('Models')
  await user.click(
    await models.findByRole('button', { name: 'Change the model for chat and explain' }),
  )
  await user.click(await screen.findByRole('link', { name: /its 51 models/ }))
  expect(await screen.findByLabelText('OpenCode key')).toHaveFocus()
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('uses a model that is missing from the list, and says when that fails', async () => {
  const user = userEvent.setup()
  const app = openApp('/settings', {
    ...server,
    'PATCH /v1/settings/llm-preferences': new Refusal(422, "lab-9 can't be used here yet."),
  })
  const models = await section('Models')
  await user.click(
    await models.findByRole('button', {
      name: 'Change the model for highlights and summaries',
    }),
  )
  const dialog = within(screen.getByRole('dialog'))
  await dialog.findByRole('region', { name: 'OpenCode Go' })
  await user.type(dialog.getByLabelText('Find a model'), 'lab-9')
  await user.click(dialog.getByRole('button', { name: /^Use “lab-9”/ }))

  expect(await dialog.findByRole('alert')).toHaveTextContent('lab-9 can’t be used here yet.')
  expect(app.callsTo('PATCH /v1/settings/llm-preferences')[0]?.body).toEqual({
    analysis: { source: 'opencode-go', model: 'lab-9' },
  })
})

test('connects a key, and keeps what was typed when it is refused', async () => {
  const user = userEvent.setup()
  let isGood = false
  const connected = { ...key, key_preview: '••••zz99' }
  const app = openApp('/settings?connect=opencode', {
    ...server,
    'GET /v1/settings/api-keys': () => ({ keys: isGood ? [connected] : [] }),
    'POST /v1/settings/api-keys': () =>
      isGood ? connected : new Refusal(422, 'OpenCode refused this key.'),
  })
  const keys = await section('Your own key')
  await user.type(await keys.findByLabelText('OpenCode key'), ' sk-zz99 ')
  await user.click(keys.getByRole('button', { name: 'Check and save' }))
  expect(await keys.findByRole('alert')).toHaveTextContent('OpenCode refused this key.')
  expect(keys.getByLabelText('OpenCode key')).toHaveValue(' sk-zz99 ')

  isGood = true
  await user.click(keys.getByRole('button', { name: 'Check and save' }))
  expect(await keys.findByText(/for the Go plan/)).toBeVisible()
  await waitFor(() => expect(app.address()).toBe('/settings'))
  expect(app.callsTo('POST /v1/settings/api-keys')[1]?.body).toEqual({
    provider: 'opencode',
    api_key: 'sk-zz99',
  })
})

test('checks and removes a key', async () => {
  const user = userEvent.setup()
  let isGone = false
  openApp('/settings', {
    ...server,
    'GET /v1/settings/api-keys': () => ({ keys: isGone ? [] : [key] }),
    'POST /v1/settings/api-keys/opencode/check': { ...key, plans: ['go', 'zen'] },
    'DELETE /v1/settings/api-keys/opencode': () => void (isGone = true),
  })
  const keys = await section('Your own key')
  await user.click(await keys.findByRole('button', { name: 'Check the OpenCode key' }))
  expect(await keys.findByText(/for the Go plan and your Zen balance/)).toBeVisible()

  await user.click(keys.getByRole('button', { name: 'Remove the OpenCode key' }))
  const dialog = within(screen.getByRole('dialog', { name: 'Remove your OpenCode key?' }))
  await user.click(dialog.getByRole('button', { name: 'Remove' }))
  expect(await keys.findByRole('button', { name: 'Connect OpenCode' })).toBeVisible()
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('says that the storage is almost full', async () => {
  const account = { ...server['GET /v2/account'], bytes: 950_000_000 }
  openApp('/settings', { ...server, 'GET /v2/account': account })
  expect(await screen.findByText(/^Your storage is almost full/)).toBeVisible()
})

test('shows what is used, and signs out other browsers', async () => {
  const user = userEvent.setup()
  let sessions = server['GET /v2/auth/sessions']
  const app = openApp('/settings', {
    ...server,
    'GET /v2/auth/sessions': () => sessions,
    'DELETE /v2/auth/sessions/s2': () => void (sessions = [session]),
  })
  const usage = await section('What you use')
  expect(await usage.findByText('62 of 100 left')).toBeVisible()
  expect(usage.getByText('12 papers, 84 MB of 1 GB')).toBeVisible()
  expect(usage.queryByText(/almost full/)).toBeNull()

  const signIn = await section('Signing in')
  expect(signIn.getByText('You sign in with GitHub as ada@example.org.')).toBeVisible()
  expect(signIn.getByText('This browser')).toBeVisible()
  expect(signIn.queryByRole('button', { name: 'Sign out Chrome on Linux' })).toBeNull()
  await user.click(signIn.getByRole('button', { name: 'Sign out Safari on an iPhone' }))
  await waitFor(() => expect(signIn.queryByText('Safari on an iPhone')).toBeNull())
  expect(signIn.queryByRole('button', { name: 'Sign out everywhere else' })).toBeNull()
  expect(app.callsTo('DELETE /v2/auth/sessions/s2')).toHaveLength(1)
})

test('deleting the account, and keeping it after all', async () => {
  const user = userEvent.setup()
  let me = ada
  const app = openApp('/settings', {
    ...server,
    'GET /v1/auth/me': () => me,
    'POST /v2/account/deletion': () => {
      me = { ...ada, delete_after: '2027-01-06T12:00:00Z' }
      return { delete_after: me.delete_after }
    },
    'DELETE /v2/account/deletion': () => void (me = ada),
  })
  const part = await section('Deleting your account')
  await user.click(await part.findByRole('button', { name: 'Delete account' }))
  const dialog = within(screen.getByRole('dialog', { name: 'Delete your account?' }))
  expect(dialog.getByRole('link', { name: 'download everything' })).toBeVisible()
  const button = dialog.getByRole('button', { name: 'Delete account' })
  expect(button).toBeDisabled()
  await user.type(dialog.getByLabelText(/^Type your username/), 'Ada')
  await user.click(button)

  const until = 'Your account will be deleted on 6 January 2027.'
  expect(await part.findByText(until, { exact: false })).toBeVisible()
  expect(app.callsTo('POST /v2/account/deletion')[0]?.body).toEqual({ username: 'Ada' })
  expect(screen.queryByRole('dialog')).toBeNull()

  // The notice above every page of the library has a button too.
  const notice = within(screen.getByRole('complementary', { name: 'Your account' }))
  expect(notice.getByText(until)).toBeVisible()
  await user.click(notice.getByRole('button', { name: 'Keep my account' }))
  expect(await part.findByRole('button', { name: 'Delete account' })).toBeVisible()
  expect(screen.queryByText(until)).toBeNull()
})

test('a copy of everything is a plain download', async () => {
  openApp('/settings', server)
  const copy = await section('A copy for yourself')
  const link = copy.getByRole('link', { name: 'Download everything' })
  expect(link).toHaveAttribute('href', '/v2/account/export')
  expect(link).toHaveAttribute('download')
  expect(await copy.findByText(/^About 84 MB/)).toBeVisible()
})
