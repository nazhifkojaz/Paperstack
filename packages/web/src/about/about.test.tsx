import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test } from 'vitest'
import { openApp, Refusal } from '@/test/app'

const signedOut = { 'GET /v1/auth/me': new Refusal(401) }

test('goes from the login page to the terms and the privacy page', async () => {
  const user = userEvent.setup()
  const app = openApp('/login', signedOut)
  await user.click(await screen.findByRole('link', { name: 'terms' }))
  expect(await screen.findByRole('heading', { name: 'Terms', level: 1 })).toBeVisible()
  expect(app.address()).toBe('/terms')
  expect(
    await screen.findByText(/^Charles Babbage runs Paperstack, and you use it/),
  ).toBeVisible()
  expect(screen.getByRole('link', { name: /^read, use and change/ })).toHaveAttribute(
    'href',
    'https://example.org/source',
  )

  await user.click(screen.getByRole('link', { name: 'Privacy' }))
  const part = within(await screen.findByRole('region', { name: 'Who is responsible' }))
  expect(part.getByText(/^Charles Babbage runs Paperstack/)).toBeVisible()
  expect(part.getByRole('link', { name: 'help@example.org' })).toHaveAttribute(
    'href',
    'mailto:help@example.org',
  )
  expect(part.getByText('Everything is on a server in Finland.')).toBeVisible()
})

test('reads well while nobody has filled in who runs it', async () => {
  openApp('/privacy', {
    ...signedOut,
    'GET /v2/about': {
      operator: null,
      contact: null,
      hosting: null,
      source_url: 'https://example.org/source',
    },
  })
  expect(
    await screen.findByText(
      /^The person who runs this website runs Paperstack .* write to the person who runs this website\.$/,
    ),
  ).toBeVisible()
})

test('offers the source code in the settings', async () => {
  openApp('/settings', {
    'GET /v1/settings/model-sources': { sources: [] },
    'GET /v1/settings/api-keys': { keys: [] },
    'GET /v2/account': { logins: [], files: 0, bytes: 0, bytes_limit: null },
    'GET /v2/auth/sessions': [],
  })
  expect(await screen.findByRole('link', { name: 'Source code' })).toHaveAttribute(
    'href',
    'https://example.org/source',
  )
  expect(screen.getByRole('link', { name: 'Privacy' })).toHaveAttribute('href', '/privacy')
})
