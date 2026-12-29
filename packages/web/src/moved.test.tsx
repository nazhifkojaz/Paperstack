import { waitFor } from '@testing-library/react'
import { expect, test } from 'vitest'
import { removeLeftovers } from '@/leftovers'
import { ada, openApp, Refusal } from '@/test/app'

const c = 'b5f0c7a4-3f0e-4d5a-9c1b-2f6f1f0a7e11'

// Signed out, because the login page then says where an address led.
test.each([
  ['/library', '/'],
  [`/library/collection/${c}`, `/collections/${c}`],
  [`/library/collection/${c}?tab=graph`, `/collections/${c}?tab=map`],
  [`/library/collection/${c}?tab=timeline`, `/collections/${c}?tab=map`],
  [`/library/collection/${c}?tab=discover`, `/collections/${c}?tab=insights`],
  [`/library/collection/${c}?tab=overview`, `/collections/${c}`],
  [`/library/collection/${c}/overview`, `/collections/${c}`],
  [`/chat/collection/${c}`, `/collections/${c}?chat=true`],
  [`/viewer/${c}`, `/papers/${c}`],
  ['/auth/callback#access_token=secret', '/'],
  ['/admin/dashboard/feature/chat?days=30', '/admin/dashboard/features/chat?days=30'],
  ['/admin/dashboard/model/opencode/z/glm-5', '/admin/dashboard/models/opencode/z/glm-5'],
  [`/admin/dashboard/user/${c}`, `/admin/dashboard/people/${c}`],
])('the old address %s leads to %s', async (old, now) => {
  const app = openApp(old, { 'GET /v1/auth/me': new Refusal(401) })
  const login = now === '/' ? '/login' : `/login?next=${encodeURIComponent(now)}`
  await waitFor(() => expect(app.address()).toBe(login))
})

test('the logins of the first version don’t stay in the browser', () => {
  localStorage.setItem('paperstack-auth', JSON.stringify({ accessToken: 'secret', user: ada }))
  localStorage.setItem('theme', 'dark')
  removeLeftovers()
  expect(localStorage.getItem('paperstack-auth')).toBeNull()
  expect(localStorage.getItem('theme')).toBe('dark')
  localStorage.clear()
})
