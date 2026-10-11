/**
 * Tests for the model drill-down page.
 *
 * Rendering contract only — aggregation correctness is covered
 * server-side. Pinned here: the slashed model id round-trips through the
 * splat route into the fetcher, KPIs/tables render from the fetcher,
 * the window comes from the URL search param, null tokens are "—"
 * (never 0), a failed fetch (unknown model → 404) shows the error note,
 * and the back link returns to the dashboard.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { DashboardModelDetail } from '@/api/admin'

vi.mock('@/api/admin', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/admin')>()),
    fetchDashboardModelDetail: vi.fn(),
}))

const admin = await import('@/api/admin')
const { AdminModelDetailPage } = await import('@/features/admin/AdminModelDetailPage')

function day(offset: number): string {
    const d = new Date()
    d.setUTCDate(d.getUTCDate() - offset)
    d.setUTCHours(0, 0, 0, 0)
    return d.toISOString()
}

const DETAIL: DashboardModelDetail = {
    provider: 'openrouter',
    // OpenRouter-style slashed id — the reason the route is a splat.
    model: 'openai/gpt-4o',
    days: 7,
    requests: 36,
    errors: 2,
    error_rate: 0.0556,
    input_tokens: 500,
    output_tokens: 120,
    cached_tokens: 250,
    cache_share: 0.5,
    avg_latency_ms: 1234.5,
    series: [
        {
            date: day(1),
            requests: 6,
            input_tokens: 500,
            output_tokens: 120,
            cached_tokens: 250,
            errors: 0,
            avg_latency_ms: 1000,
        },
        {
            date: day(0),
            requests: 30,
            input_tokens: null,
            output_tokens: null,
            cached_tokens: null,
            errors: 2,
            avg_latency_ms: null,
        },
    ],
    features: [
        { feature: 'chat', events: 32, input_tokens: 500, output_tokens: 120, cached_tokens: 250 },
        { feature: 'summary', events: 4, input_tokens: null, output_tokens: null, cached_tokens: null },
    ],
    key_modes: [
        { key_mode: 'app', requests: 30, input_tokens: 500, output_tokens: 120, cached_tokens: 250 },
        { key_mode: 'byok', requests: 6, input_tokens: null, output_tokens: null, cached_tokens: null },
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
                    <Route path="/admin/dashboard" element={<div>dashboard-stub</div>} />
                    <Route path="/admin/dashboard/model/:provider/*" element={<AdminModelDetailPage />} />
                </Routes>
            </MemoryRouter>
        </QueryClientProvider>,
    )
}

beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(admin.fetchDashboardModelDetail).mockResolvedValue(DETAIL)
})

describe('AdminModelDetailPage', () => {
    it('resolves the slashed model id from the splat and renders KPIs, charts and both tables', async () => {
        wrapper('/admin/dashboard/model/openrouter/openai/gpt-4o')

        expect(await screen.findByText('peak 30')).toBeInTheDocument()
        // The slashed id arrives whole via the splat.
        expect(admin.fetchDashboardModelDetail).toHaveBeenCalledWith(
            'openrouter',
            'openai/gpt-4o',
            7,
        )
        expect(screen.getByRole('heading', { name: 'openai/gpt-4o' })).toBeInTheDocument()
        // KPI strip: requests, derived rates, latency formatting.
        expect(screen.getAllByText('36').length).toBeGreaterThan(0)
        expect(screen.getByText('5.6% error rate')).toBeInTheDocument()
        expect(screen.getByText('50% from cache')).toBeInTheDocument()
        expect(screen.getAllByText('1.2 s').length).toBeGreaterThan(0)
        // Tables: features use friendly labels; key modes use chips.
        expect(screen.getByText('Chat')).toBeInTheDocument()
        expect(screen.getByText('Summaries')).toBeInTheDocument()
        expect(screen.getByText('app key')).toBeInTheDocument()
        expect(screen.getByText('OpenRouter key')).toBeInTheDocument()
    })

    it('renders null tokens as em dashes, never zeros', async () => {
        wrapper('/admin/dashboard/model/openrouter/openai/gpt-4o')

        await screen.findByText('OpenRouter key')
        // byok row and day-0 series report nothing: em dashes, not zeros.
        expect(screen.getAllByText('—').length).toBeGreaterThan(0)
    })

    it('reads the window from the URL search param', async () => {
        wrapper('/admin/dashboard/model/openrouter/openai/gpt-4o?days=30')

        await screen.findByRole('heading', { name: 'openai/gpt-4o' })
        expect(admin.fetchDashboardModelDetail).toHaveBeenCalledWith(
            'openrouter',
            'openai/gpt-4o',
            30,
        )
    })

    it('shows an error note when the fetch fails (unknown model → 404)', async () => {
        vi.mocked(admin.fetchDashboardModelDetail).mockRejectedValue(new Error('404'))

        wrapper('/admin/dashboard/model/openrouter/vendor/nope')

        expect(await screen.findByText(/couldn't load usage for/i)).toBeInTheDocument()
        expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument()
    })

    it('links back to the dashboard', async () => {
        wrapper('/admin/dashboard/model/openrouter/openai/gpt-4o')

        fireEvent.click(await screen.findByRole('link', { name: /dashboard/i }))
        expect(await screen.findByText('dashboard-stub')).toBeInTheDocument()
    })
})
