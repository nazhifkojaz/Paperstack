/**
 * Tests for the admin console's client-side guards.
 *
 * These are all *mirrors* of server-side rules. None of them is a security
 * boundary — `require_admin` and the route handlers are. They exist so the UI
 * never offers an action the API will reject, and so a non-admin gets a
 * redirect instead of a screen full of 403s.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { useAuthStore } from '@/stores/authStore'
import type { User } from '@/types/user'

vi.mock('@/api/admin', () => ({
    fetchAdminModels: vi.fn(),
    fetchAdminSettings: vi.fn(),
    fetchAdminUsers: vi.fn(),
    fetchTierQuotas: vi.fn(),
    fetchAuditEntries: vi.fn(),
    updateAdminUser: vi.fn(),
    resetAdminUserQuota: vi.fn(),
    updateTierQuotas: vi.fn(),
}))

const admin = await import('@/api/admin')
const { AdminLayout } = await import('@/layouts/AdminLayout')
const { AdminUsersPage } = await import('@/features/admin/AdminUsersPage')
const { AdminTiersPage } = await import('@/features/admin/AdminTiersPage')

const ADMIN_USER: User = {
    id: 'admin-1',
    email: 'owner@example.com',
    display_name: 'Owner',
    storage_provider: 'github',
    role: 'admin',
    tier: 'paid',
}

function wrapper(ui: React.ReactNode, { initialPath = '/admin' } = {}) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } },
    })
    return render(
        <QueryClientProvider client={queryClient}>
            <MemoryRouter initialEntries={[initialPath]}>
                <Routes>
                    <Route path="/admin" element={ui} />
                    <Route path="/library" element={<div>Library</div>} />
                </Routes>
            </MemoryRouter>
        </QueryClientProvider>,
    )
}

beforeEach(() => {
    vi.clearAllMocks()
    useAuthStore.getState().logout()
    vi.mocked(admin.fetchAdminModels).mockResolvedValue([])
    vi.mocked(admin.fetchAdminSettings).mockResolvedValue([])
    vi.mocked(admin.fetchAdminUsers).mockResolvedValue({
        users: [],
        total: 0,
        limit: 25,
        offset: 0,
    })
})

describe('AdminLayout guard', () => {
    it('redirects a non-admin away from the console', async () => {
        useAuthStore.getState().setAuth({ ...ADMIN_USER, role: 'user' }, 'token', 'refresh')

        wrapper(<AdminLayout />)

        expect(await screen.findByText('Library')).toBeInTheDocument()
    })

    it('renders the console for an admin', async () => {
        useAuthStore.getState().setAuth(ADMIN_USER, 'token', 'refresh')

        wrapper(<AdminLayout />)

        expect(await screen.findByText('Operations')).toBeInTheDocument()
        expect(screen.getByRole('navigation', { name: /admin sections/i })).toBeInTheDocument()
    })

    it('does not fetch admin data for a non-admin', async () => {
        useAuthStore.getState().setAuth({ ...ADMIN_USER, role: 'user' }, 'token', 'refresh')

        wrapper(<AdminLayout />)
        await screen.findByText('Library')

        // The redirect happens before the layout's queries mount, so a
        // non-admin never even generates a 403 in the API logs.
        expect(admin.fetchAdminModels).not.toHaveBeenCalled()
    })
})

describe('AdminUsersPage self-demotion guard', () => {
    beforeEach(() => {
        useAuthStore.getState().setAuth(ADMIN_USER, 'token', 'refresh')
        vi.mocked(admin.fetchAdminUsers).mockResolvedValue({
            users: [
                {
                    id: ADMIN_USER.id,
                    email: 'owner@example.com',
                    display_name: 'Owner',
                    role: 'admin',
                    tier: 'paid',
                    created_at: '2026-08-22T00:00:00Z',
                },
                {
                    id: 'user-2',
                    email: 'someone@example.com',
                    display_name: 'Someone',
                    role: 'user',
                    tier: 'free',
                    created_at: '2026-08-22T00:00:00Z',
                },
            ],
            total: 2,
            limit: 25,
            offset: 0,
        })
    })

    it('disables the role control on your own row', async () => {
        wrapper(<AdminUsersPage />)

        const ownRole = await screen.findByRole('combobox', { name: /role for owner@example\.com/i })
        expect(ownRole).toBeDisabled()
    })

    it('leaves the role control enabled for everyone else', async () => {
        wrapper(<AdminUsersPage />)

        const otherRole = await screen.findByRole('combobox', {
            name: /role for someone@example\.com/i,
        })
        expect(otherRole).not.toBeDisabled()
    })

    it('keeps your own tier editable', async () => {
        // Only the role is protected. Dropping yourself to the free tier to
        // reproduce a free-user bug is the point of separate role/tier columns.
        wrapper(<AdminUsersPage />)

        const ownTier = await screen.findByRole('combobox', { name: /tier for owner@example\.com/i })
        expect(ownTier).not.toBeDisabled()
    })
})

describe('AdminTiersPage unlimited toggle', () => {
    beforeEach(() => {
        useAuthStore.getState().setAuth(ADMIN_USER, 'token', 'refresh')
        vi.mocked(admin.fetchTierQuotas).mockResolvedValue([
            { tier: 'free', feature: 'daily_credits', daily_limit: 200 },
            { tier: 'paid', feature: 'daily_credits', daily_limit: 2000 },
        ])
        vi.mocked(admin.updateTierQuotas).mockResolvedValue([])
    })

    it('sends -1 when a budget is switched to unlimited', async () => {
        wrapper(<AdminTiersPage />)

        const toggle = await screen.findByRole('button', {
            name: 'Remove the daily budget for paid Daily credits',
        })
        fireEvent.click(toggle)
        fireEvent.click(screen.getByRole('button', { name: /save 1 change/i }))

        await waitFor(() => expect(admin.updateTierQuotas).toHaveBeenCalled())
        expect(vi.mocked(admin.updateTierQuotas).mock.calls[0][0]).toContainEqual({
            tier: 'paid',
            feature: 'daily_credits',
            daily_limit: -1,
        })
    })

    it('disables the number field while unlimited is on', async () => {
        wrapper(<AdminTiersPage />)

        const toggle = await screen.findByRole('button', {
            name: 'Remove the daily budget for free Daily credits',
        })
        fireEvent.click(toggle)

        expect(screen.getByLabelText('Daily credits for free tier')).toBeDisabled()
    })

    it('restores the tier default when unlimited is switched back off', async () => {
        // Toggling off used to land on a hardcoded 50, which is a request
        // count, not a credit budget — and never right for the paid tier.
        wrapper(<AdminTiersPage />)

        const toggle = await screen.findByRole('button', {
            name: 'Remove the daily budget for paid Daily credits',
        })
        fireEvent.click(toggle)
        fireEvent.click(
            screen.getByRole('button', {
                name: 'Set a daily budget for paid Daily credits',
            }),
        )

        expect(screen.getByLabelText('Daily credits for paid tier')).toHaveValue(2000)
    })

    it('saves nothing when no budget was touched', async () => {
        wrapper(<AdminTiersPage />)

        expect(await screen.findByRole('button', { name: /save changes/i })).toBeDisabled()
    })
})
