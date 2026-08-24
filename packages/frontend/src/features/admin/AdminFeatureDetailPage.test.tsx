/**
 * Tests for the feature drill-down page.
 *
 * Rendering contract only — aggregation correctness is covered
 * server-side. Pinned here: KPIs/tables render from the fetcher, the
 * window comes from the URL search param, null tokens are "—" (never 0),
 * and a failed fetch (unknown slug → 422) shows the error note.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { DashboardFeatureDetail } from '@/api/admin'

vi.mock('@/api/admin', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/admin')>()),
    fetchDashboardFeatureDetail: vi.fn(),
}))

const admin = await import('@/api/admin')
const { AdminFeatureDetailPage } = await import('@/features/admin/AdminFeatureDetailPage')

function day(offset: number): string {
    const d = new Date()
    d.setUTCDate(d.getUTCDate() - offset)
    d.setUTCHours(0, 0, 0, 0)
    return d.toISOString()
}

const DETAIL: DashboardFeatureDetail = {
    feature: 'chat',
    days: 7,
    events: 36,
    errors: 2,
    distinct_users: 3,
    input_tokens: 500,
    output_tokens: 120,
    cached_tokens: null,
    avg_latency_ms: 1234.5,
    series: [
        { date: day(1), events: 10, errors: 1, input_tokens: 500, output_tokens: 120, cached_tokens: null, active_users: 2 },
        { date: day(0), events: 30, errors: 2, input_tokens: null, output_tokens: null, cached_tokens: null, active_users: 4 },
    ],
    models: [
        {
            model: 'gpt-5.2',
            provider: 'openai',
            key_mode: 'byok',
            requests: 36,
            input_tokens: 500,
            output_tokens: 120,
            cached_tokens: null,
            avg_latency_ms: 1234.5,
            errors: 2,
        },
    ],
    users: [
        {
            user_id: 'u1',
            email: 'heavy@example.com',
            display_name: 'Heavy User',
            events: 30,
            input_tokens: 1000,
            output_tokens: 500,
            cached_tokens: null,
            total_tokens: 1500,
        },
        {
            user_id: null,
            email: null,
            display_name: null,
            events: 4,
            input_tokens: null,
            output_tokens: null,
            cached_tokens: null,
            total_tokens: null,
        },
    ],
}

function wrapper(route: string) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } },
    })
    return render(
        <QueryClientProvider client={queryClient}>
            <MemoryRouter initialEntries={[route]}>
                <Routes>
                    <Route
                        path="/admin/dashboard/feature/:feature"
                        element={<AdminFeatureDetailPage />}
                    />
                </Routes>
            </MemoryRouter>
        </QueryClientProvider>,
    )
}

beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(admin.fetchDashboardFeatureDetail).mockResolvedValue(DETAIL)
})

describe('AdminFeatureDetailPage', () => {
    it('renders the friendly feature label, KPIs, charts and both tables', async () => {
        wrapper('/admin/dashboard/feature/chat')

        // Await a data-dependent node first; the heading renders before
        // the fetch resolves.
        expect(await screen.findByText('peak 30')).toBeInTheDocument()
        // Friendly label from FEATURE_LABELS, not the raw slug.
        expect(screen.getByRole('heading', { name: 'Chat' })).toBeInTheDocument()
        // KPI strip: calls, tokens, latency (1.2 s formatting). Values
        // recur across the KPI strip and the tables, so match all.
        expect(screen.getAllByText('36').length).toBeGreaterThan(0)
        expect(screen.getAllByText('1.2 s').length).toBeGreaterThan(0)
        // Stacked tokens chart legend ("Input" etc. also appear as table
        // headers, so match all).
        expect(screen.getAllByText('Input').length).toBeGreaterThan(1)
        expect(screen.getAllByText('Output').length).toBeGreaterThan(1)
        expect(screen.getAllByText('Cached').length).toBeGreaterThan(1)
        // Tables.
        expect(screen.getByText('gpt-5.2')).toBeInTheDocument()
        expect(screen.getByText('BYOK')).toBeInTheDocument()
        expect(screen.getByText('Heavy User')).toBeInTheDocument()
        expect(screen.getByText('System / background')).toBeInTheDocument()
    })

    it('renders null tokens as em dashes, never zeros', async () => {
        wrapper('/admin/dashboard/feature/chat')

        await screen.findByText('System / background')
        // cached_tokens is null everywhere in the fixture.
        expect(screen.getAllByText('—').length).toBeGreaterThan(0)
    })

    it('reads the window from the URL search param', async () => {
        wrapper('/admin/dashboard/feature/chat?days=30')

        await screen.findByRole('heading', { name: 'Chat' })
        expect(admin.fetchDashboardFeatureDetail).toHaveBeenCalledWith('chat', 30)
    })

    it('supports the 90-day window', async () => {
        wrapper('/admin/dashboard/feature/chat?days=90')

        await screen.findByRole('heading', { name: 'Chat' })
        expect(admin.fetchDashboardFeatureDetail).toHaveBeenCalledWith('chat', 90)
    })

    it('defaults to the 7-day window without a param', async () => {
        wrapper('/admin/dashboard/feature/chat')

        await screen.findByRole('heading', { name: 'Chat' })
        expect(admin.fetchDashboardFeatureDetail).toHaveBeenCalledWith('chat', 7)
    })

    it('shows an error note when the fetch fails (unknown slug)', async () => {
        vi.mocked(admin.fetchDashboardFeatureDetail).mockRejectedValue(new Error('422'))

        wrapper('/admin/dashboard/feature/not-a-feature')

        expect(await screen.findByText(/couldn't load usage for/i)).toBeInTheDocument()
        expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument()
    })
})
