/**
 * Tests for the user drill-down page.
 *
 * Rendering contract only — aggregation correctness is covered
 * server-side. Pinned here: identity in the page head (display name +
 * email; the system sentinel renders "System / background"), KPIs and
 * tables render from the fetcher, the window comes from the URL search
 * param, null tokens are "—" (never 0), and a failed fetch (unknown
 * UUID → 404) shows the error note.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { DashboardUserDetail } from '@/api/admin'

vi.mock('@/api/admin', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/admin')>()),
    fetchDashboardUserDetail: vi.fn(),
}))

const admin = await import('@/api/admin')
const { AdminUserDetailPage } = await import('@/features/admin/AdminUserDetailPage')

function day(offset: number): string {
    const d = new Date()
    d.setUTCDate(d.getUTCDate() - offset)
    d.setUTCHours(0, 0, 0, 0)
    return d.toISOString()
}

const USER_DETAIL: DashboardUserDetail = {
    user_id: '11111111-1111-1111-1111-111111111111',
    email: 'heavy@example.com',
    display_name: 'Heavy User',
    is_system: false,
    days: 7,
    calls: 36,
    errors: 2,
    input_tokens: 500,
    output_tokens: 120,
    cached_tokens: null,
    active_days: 4,
    features_used: 2,
    series: [
        { date: day(1), events: 10, errors: 1, input_tokens: 500, output_tokens: 120, cached_tokens: null, active_users: 1 },
        { date: day(0), events: 30, errors: 2, input_tokens: null, output_tokens: null, cached_tokens: null, active_users: 1 },
        { date: day(2), events: 0, errors: 0, input_tokens: null, output_tokens: null, cached_tokens: null, active_users: 0 },
    ],
    features: [
        { feature: 'chat', events: 32, input_tokens: 400, output_tokens: 100, cached_tokens: null },
        { feature: 'summary', events: 4, input_tokens: 100, output_tokens: 20, cached_tokens: null },
    ],
    models: [
        {
            model: 'openai/gpt-4o',
            provider: 'openrouter',
            key_mode: 'byok',
            requests: 36,
            input_tokens: 500,
            output_tokens: 120,
            cached_tokens: null,
            avg_latency_ms: 1234.5,
            errors: 2,
        },
    ],
}

const SYSTEM_DETAIL: DashboardUserDetail = {
    ...USER_DETAIL,
    user_id: null,
    email: null,
    display_name: null,
    is_system: true,
    calls: 4,
    errors: 0,
    active_days: 2,
    features_used: 1,
}

function wrapper(route: string) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } },
    })
    return render(
        <QueryClientProvider client={queryClient}>
            <MemoryRouter initialEntries={[route]}>
                <Routes>
                    <Route path="/admin/dashboard" element={<div>dashboard-stub</div>} />
                    <Route path="/admin/dashboard/user/:userId" element={<AdminUserDetailPage />} />
                </Routes>
            </MemoryRouter>
        </QueryClientProvider>,
    )
}

beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(admin.fetchDashboardUserDetail).mockResolvedValue(USER_DETAIL)
})

describe('AdminUserDetailPage', () => {
    it('renders identity, KPIs, charts and both tables for a real user', async () => {
        wrapper('/admin/dashboard/user/11111111-1111-1111-1111-111111111111')

        expect(await screen.findByText('peak 30')).toBeInTheDocument()
        expect(admin.fetchDashboardUserDetail).toHaveBeenCalledWith(
            '11111111-1111-1111-1111-111111111111',
            7,
        )
        // Identity: display name as title, email underneath.
        expect(screen.getByRole('heading', { name: 'Heavy User' })).toBeInTheDocument()
        expect(screen.getByText('heavy@example.com')).toBeInTheDocument()
        // KPI strip.
        expect(screen.getAllByText('36').length).toBeGreaterThan(0)
        expect(screen.getByText('of 7 in window')).toBeInTheDocument()
        expect(screen.getByText('distinct features')).toBeInTheDocument()
        // Tables: friendly feature labels, slashed model id, key-mode chips.
        expect(screen.getByText('Chat')).toBeInTheDocument()
        expect(screen.getByText('Summaries')).toBeInTheDocument()
        expect(screen.getByText('openai/gpt-4o')).toBeInTheDocument()
        expect(screen.getByText('OpenRouter key')).toBeInTheDocument()
    })

    it('renders the system sentinel as "System / background"', async () => {
        vi.mocked(admin.fetchDashboardUserDetail).mockResolvedValue(SYSTEM_DETAIL)

        wrapper('/admin/dashboard/user/system')

        expect(await screen.findByText('peak 30')).toBeInTheDocument()
        expect(admin.fetchDashboardUserDetail).toHaveBeenCalledWith('system', 7)
        expect(
            screen.getByRole('heading', { name: 'System / background' }),
        ).toBeInTheDocument()
        expect(screen.getByText('usage_events rows with no acting user')).toBeInTheDocument()
    })

    it('renders null tokens as em dashes, never zeros', async () => {
        wrapper('/admin/dashboard/user/11111111-1111-1111-1111-111111111111')

        await screen.findByText('Heavy User')
        // cached_tokens is null everywhere in the fixture.
        expect(screen.getAllByText('—').length).toBeGreaterThan(0)
    })

    it('reads the window from the URL search param', async () => {
        wrapper('/admin/dashboard/user/11111111-1111-1111-1111-111111111111?days=30')

        await screen.findByRole('heading', { name: 'Heavy User' })
        expect(admin.fetchDashboardUserDetail).toHaveBeenCalledWith(
            '11111111-1111-1111-1111-111111111111',
            30,
        )
    })

    it('shows an error note when the fetch fails (unknown user → 404)', async () => {
        vi.mocked(admin.fetchDashboardUserDetail).mockRejectedValue(new Error('404'))

        wrapper('/admin/dashboard/user/22222222-2222-2222-2222-222222222222')

        expect(await screen.findByText(/couldn't load usage for this user/i)).toBeInTheDocument()
        expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument()
    })

    it('links back to the dashboard', async () => {
        vi.mocked(admin.fetchDashboardUserDetail).mockResolvedValue(SYSTEM_DETAIL)

        wrapper('/admin/dashboard/user/system')
        fireEvent.click(await screen.findByRole('link', { name: /dashboard/i }))
        expect(await screen.findByText('dashboard-stub')).toBeInTheDocument()
    })
})
