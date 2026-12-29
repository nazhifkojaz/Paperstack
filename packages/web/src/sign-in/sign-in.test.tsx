import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test } from 'vitest'
import { readLoginSearch } from '@/sign-in/search'
import { ada, openApp, Refusal } from '@/test/app'

const signedOut = { 'GET /v1/auth/me': new Refusal(401) }
const newcomer = { ...ada, username: 'user-0123456789ab', display_name: 'Ada', profile_completed: false }

test('people who are not signed in see the login page', async () => {
  const app = openApp('/', signedOut)
  const google = await screen.findByRole('link', { name: 'Continue with Google' })
  expect(google).toHaveAttribute('href', '/v2/auth/google/login')
  expect(screen.getByRole('link', { name: 'Continue with GitHub' })).toBeVisible()
  expect(app.address()).toBe('/login')
})

test('signing in leads to the page that someone wanted', async () => {
  openApp('/papers/p1?page=3', signedOut)
  const google = await screen.findByRole('link', { name: 'Continue with Google' })
  const address = new URL(google.getAttribute('href') ?? '', 'https://beta.test')
  expect(address.pathname).toBe('/v2/auth/google/login')
  expect(address.searchParams.get('next')).toBe('/papers/p1?page=3')
})

test('only pages of our own can be wanted', () => {
  for (const next of ['https://evil.test', '//evil.test', '/\\evil.test', 'papers', '/', 7]) {
    expect(readLoginSearch({ next })).toEqual({})
  }
  expect(readLoginSearch({ next: '/settings', error: 'expired' })).toEqual({
    next: '/settings',
    error: 'expired',
  })
})

test.each([
  ['use_github', /Continue with GitHub, as you did before/],
  ['not_invited', /isn’t on the list/],
  ['<b>anything</b>', /Signing in didn’t work/],
])('the login page explains %s', async (error, message) => {
  openApp(`/login?error=${encodeURIComponent(error)}`, signedOut)
  expect(await screen.findByRole('alert')).toHaveTextContent(message)
})

test('people who are signed in skip the login page', async () => {
  const app = openApp('/login')
  expect(await screen.findByRole('heading', { name: 'All papers' })).toBeVisible()
  expect(app.address()).toBe('/')
})

test('a session that ends leads back to the login page', async () => {
  let isOver = false
  const app = openApp('/', {
    'GET /v1/auth/me': () => (isOver ? new Refusal(401) : ada),
    'GET /v2/papers': () => {
      isOver = true
      return new Refusal(401)
    },
  })
  await screen.findByRole('link', { name: 'Continue with Google' })
  expect(app.address()).toBe('/login')
})

test('a server that is down is not mistaken for being signed out', async () => {
  const app = openApp('/', { 'GET /v1/auth/me': new Refusal(400, 'Closed for repairs.') })
  expect(await screen.findByText('Closed for repairs.')).toBeVisible()
  expect(app.address()).toBe('/')
})

test('newcomers fill in their card first', async () => {
  const user = userEvent.setup()
  const app = openApp('/', {
    'GET /v1/auth/me': newcomer,
    'GET /v1/profile/username-available': { username: 'ada', available: true, reason: null },
    'POST /v1/profile/setup': ada,
  })
  const handle = await screen.findByLabelText('Handle')
  expect(app.address()).toBe('/welcome')
  // A name that was assigned isn't offered as if it were a suggestion.
  expect(handle).toHaveValue('')
  expect(screen.getByLabelText('Name')).toHaveValue('Ada')

  await user.type(handle, 'A!')
  expect(screen.getByText('Handles are at least 3 characters.')).toBeVisible()
  await user.clear(handle)
  await user.type(handle, 'Ada')
  expect(await screen.findByText('Available')).toBeVisible()
  await user.type(screen.getByLabelText('Research interests'), 'engines, , poetry ')
  await user.click(screen.getByRole('button', { name: 'Start using Paperstack' }))

  await screen.findByRole('heading', { name: 'All papers' })
  expect(app.callsTo('POST /v1/profile/setup')[0]?.body).toEqual({
    username: 'ada',
    display_name: 'Ada',
    affiliation: null,
    research_interests: ['engines', 'poetry'],
  })
})

test('a handle someone else just took keeps the rest of the card', async () => {
  const user = userEvent.setup()
  openApp('/welcome', {
    'GET /v1/auth/me': { ...newcomer, username: 'ada' },
    'GET /v1/profile/username-available': { username: 'ada', available: true, reason: null },
    'POST /v1/profile/setup': new Refusal(409, 'This handle is taken.'),
  })
  await user.click(await screen.findByRole('button', { name: 'Start using Paperstack' }))
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('This handle is taken.'))
  expect(screen.getByLabelText('Name')).toHaveValue('Ada')
})
