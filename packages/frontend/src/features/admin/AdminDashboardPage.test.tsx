/**
 * Tests for the admin usage dashboard page.
 *
 * The aggregation logic is covered server-side; these tests cover the
 * rendering contract the backend notes call out: null token fields render as
 * "—" (never 0), app-key usage carries the amber "costs money" marker, and
 * null-user rows are shown as system/background work.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type {
    DashboardModelsResponse,
    DashboardOverview,
    DashboardTopUsersResponse,
    DashboardUsageResponse,
} from '@/api/admin'

vi.mock('@/api/admin', () => ({
    fetchDashboardOverview: vi.fn(),
    fetchDashboardUsage: vi.fn(),
    fetchDashboardModels: vi.fn(),
    fetchDashboardTopUsers: vi.fn(),
}))

const admin = await import('@/api/admin')
const { AdminDashboardPage } = await import('@/features/admin/AdminDashboardPage')

const OVERVIEW: DashboardOverview = {
    total_users: 42,
    signups_7d: 3,
    signups_30d: 11,
    active_users_today: 5,
    events_today: 87,
    errors_today: 0,
    tokens_in_today: 1_200_000,
    tokens_out_today: 345_000,
    tokens_cached_today: null,
}

function day(offset: number): string {
    const d = new Date()
    d.setUTCDate(d.getUTCDate() - offset)
    d.setUTCHours(0, 0, 0, 0)
    return d.toISOString()
}

const USAGE: DashboardUsageResponse = {
    days: 7,
    series: [
        { date: day(1), events: 10, input_tokens: 500, output_tokens: 120, cached_tokens: null, active_users: 2 },
        { date: day(0), events: 30, input_tokens: null, output_tokens: null, cached_tokens: null, active_users: 4 },
    ],
    features: [
        { feature: 'chat', events: 36, input_tokens: 500, output_tokens: 120, cached_tokens: null },
        { feature: 'summary', events: 4, input_tokens: 800, output_tokens: 90, cached_tokens: 100 },
    ],
    growth: [
        { date: day(1), signups: 1 },
        { date: day(0), signups: 0 },
    ],
    activity: [
        { date: day(1), pdfs: 2, chat_messages: 9 },
        { date: day(0), pdfs: 1, chat_messages: 14 },
    ],
}

const MODELS: DashboardModelsResponse = {
    days: 7,
    models: [
        {
            model: 'nemotron-3-super-120b-a12b:free',
            provider: 'openrouter',
            key_mode: 'app',
            requests: 55,
            input_tokens: 900_000,
            output_tokens: 200_000,
            cached_tokens: 100_000,
            avg_latency_ms: 1234.5,
            errors: 2,
        },
        {
            model: 'gpt-5.2',
            provider: 'openai',
            key_mode: 'byok',
            requests: 3,
            input_tokens: null,
            output_tokens: null,
            cached_tokens: null,
            avg_latency_ms: null,
            errors: 0,
        },
    ],
}

const TOP_USERS: DashboardTopUsersResponse = {
    days: 7,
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
            input_tokens: 100,
            output_tokens: 20,
            cached_tokens: null,
            total_tokens: 120,
        },
    ],
}

function wrapper(ui: React.ReactNode) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } },
    })
    return render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>)
}

beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(admin.fetchDashboardOverview).mockResolvedValue(OVERVIEW)
    vi.mocked(admin.fetchDashboardUsage).mockResolvedValue(USAGE)
    vi.mocked(admin.fetchDashboardModels).mockResolvedValue(MODELS)
    vi.mocked(admin.fetchDashboardTopUsers).mockResolvedValue(TOP_USERS)
})

describe('AdminDashboardPage', () => {
    it('renders the overview cards, with null tokens as "—"', async () => {
        wrapper(<AdminDashboardPage />)

        expect(await screen.findByText('42')).toBeInTheDocument()
        expect(screen.getByText('87')).toBeInTheDocument()
        // tokens_cached_today is null in the fixture: an em dash, never 0.
        expect(screen.getByText(/— from cache/)).toBeInTheDocument()
    })

    it('queries all windowed endpoints with the default 7-day window', async () => {
        wrapper(<AdminDashboardPage />)

        await screen.findByText('42')
        expect(admin.fetchDashboardUsage).toHaveBeenCalledWith(7)
        expect(admin.fetchDashboardModels).toHaveBeenCalledWith(7)
        expect(admin.fetchDashboardTopUsers).toHaveBeenCalledWith(7)
        expect(admin.fetchDashboardOverview).toHaveBeenCalled()
    })

    it('renders per-feature rows with friendly labels', async () => {
        wrapper(<AdminDashboardPage />)

        expect(await screen.findByText('Chat')).toBeInTheDocument()
        expect(screen.getByText('Summaries')).toBeInTheDocument()
    })

    it('marks app-key usage as the spend marker and BYOK as muted', async () => {
        wrapper(<AdminDashboardPage />)

        expect(await screen.findByText('nemotron-3-super-120b-a12b:free')).toBeInTheDocument()
        expect(screen.getByText('app key')).toBeInTheDocument()
        expect(screen.getByText('BYOK')).toBeInTheDocument()
        // Unreported tokens and latency render as em dashes, not zeros.
        expect(screen.getAllByText('—').length).toBeGreaterThan(0)
        // Errors surface as a count, not swallowed.
        expect(screen.getByText('2')).toBeInTheDocument()
    })

    it('renders null-user rows as system/background work', async () => {
        wrapper(<AdminDashboardPage />)

        expect(await screen.findByText('Heavy User')).toBeInTheDocument()
        expect(screen.getByText('System / background')).toBeInTheDocument()
    })

    it('shows an error note with retry when the overview fails', async () => {
        vi.mocked(admin.fetchDashboardOverview).mockRejectedValue(new Error('boom'))

        wrapper(<AdminDashboardPage />)

        expect(await screen.findByText(/couldn't load the overview/i)).toBeInTheDocument()
        expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument()
    })
})
