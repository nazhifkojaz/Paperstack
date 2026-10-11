/**
 * Tests for the admin usage dashboard page.
 *
 * The aggregation logic is covered server-side; these tests cover the
 * rendering contract the backend notes call out: null token fields render as
 * "—" (never 0), app-key usage carries the amber "costs money" marker, and
 * null-user rows are shown as system/background work.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type {
    DashboardModelsResponse,
    DashboardOverview,
    DashboardTopUsersResponse,
    DashboardUsageResponse,
} from '@/api/admin'

vi.mock('@/api/admin', async (importOriginal) => ({
    // Keep real non-fetcher exports (modelDetailPath) so navigation
    // tests pin the actual link construction, mock only the fetchers.
    ...(await importOriginal<typeof import('@/api/admin')>()),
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
        { date: day(1), events: 10, errors: 2, input_tokens: 500, output_tokens: 120, cached_tokens: null, active_users: 2 },
        { date: day(0), events: 30, errors: 2, input_tokens: null, output_tokens: null, cached_tokens: null, active_users: 4 },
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
            // OpenRouter-style slashed id — the model rows must link with
            // the slashes preserved (each segment encoded separately).
            model: 'openai/gpt-4o',
            provider: 'openrouter',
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
    return render(
        <QueryClientProvider client={queryClient}>
            <MemoryRouter initialEntries={['/admin/dashboard']}>
                <Routes>
                    <Route path="/admin/dashboard" element={ui} />
                    <Route
                        path="/admin/dashboard/feature/:feature"
                        element={<div>feature-detail-stub</div>}
                    />
                    <Route
                        path="/admin/dashboard/model/:provider/*"
                        element={<LocationStub label="model-detail-stub" />}
                    />
                    <Route
                        path="/admin/dashboard/user/:userId"
                        element={<LocationStub label="user-detail-stub" />}
                    />
                </Routes>
            </MemoryRouter>
        </QueryClientProvider>,
    )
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

    it('navigates to the feature detail on row click and on Enter', async () => {
        const view = wrapper(<AdminDashboardPage />)

        const row = (await screen.findByText('Chat')).closest('tr') as HTMLElement
        fireEvent.click(row)
        expect(await screen.findByText('feature-detail-stub')).toBeInTheDocument()
        view.unmount()

        // Fresh render for the keyboard path.
        wrapper(<AdminDashboardPage />)
        const summaryRow = (await screen.findByText('Summaries')).closest('tr') as HTMLElement
        summaryRow.focus()
        fireEvent.keyDown(summaryRow, { key: 'Enter' })
        expect(await screen.findByText('feature-detail-stub')).toBeInTheDocument()
    })

    it('marks app-key usage as the spend marker and names the key a user paid with', async () => {
        wrapper(<AdminDashboardPage />)

        const model = await screen.findByText('nemotron-3-super-120b-a12b:free')
        expect(screen.getByText('app key')).toBeInTheDocument()
        expect(screen.getByText('OpenRouter key')).toBeInTheDocument()
        // Unreported tokens and latency render as em dashes, not zeros.
        expect(screen.getAllByText('—').length).toBeGreaterThan(0)
        // Errors surface as a count, not swallowed. Scoped to the table —
        // chart scale labels also render bare numbers.
        const table = model.closest('table')
        expect(table).not.toBeNull()
        expect(within(table as HTMLElement).getByText('2')).toBeInTheDocument()
    })

    it('navigates to the model detail with the slashed id preserved, on click and on Enter', async () => {
        const view = wrapper(<AdminDashboardPage />)

        // The slashed OpenRouter id must reach the splat route with its
        // slashes intact — never %2F, never truncated at the first slash.
        const row = (await screen.findByText('openai/gpt-4o')).closest('tr') as HTMLElement
        fireEvent.click(row)
        expect(
            await screen.findByText(
                'model-detail-stub:/admin/dashboard/model/openrouter/openai/gpt-4o',
            ),
        ).toBeInTheDocument()
        view.unmount()

        // Fresh render for the keyboard path.
        wrapper(<AdminDashboardPage />)
        const again = (await screen.findByText('openai/gpt-4o')).closest('tr') as HTMLElement
        again.focus()
        fireEvent.keyDown(again, { key: 'Enter' })
        expect(
            await screen.findByText(
                'model-detail-stub:/admin/dashboard/model/openrouter/openai/gpt-4o',
            ),
        ).toBeInTheDocument()
    })

    it('renders null-user rows as system/background work', async () => {
        wrapper(<AdminDashboardPage />)

        expect(await screen.findByText('Heavy User')).toBeInTheDocument()
        expect(screen.getByText('System / background')).toBeInTheDocument()
    })

    it('links user rows to their detail page; the null row goes to /user/system', async () => {
        const view = wrapper(<AdminDashboardPage />)

        const row = (await screen.findByText('Heavy User')).closest('tr') as HTMLElement
        fireEvent.click(row)
        expect(
            await screen.findByText('user-detail-stub:/admin/dashboard/user/u1'),
        ).toBeInTheDocument()
        view.unmount()

        // The null-user row addresses the system sentinel, not a UUID.
        wrapper(<AdminDashboardPage />)
        const systemRow = (
            await screen.findByText('System / background')
        ).closest('tr') as HTMLElement
        fireEvent.click(systemRow)
        expect(
            await screen.findByText('user-detail-stub:/admin/dashboard/user/system'),
        ).toBeInTheDocument()
    })

    it('shows an error note with retry when the overview fails', async () => {
        vi.mocked(admin.fetchDashboardOverview).mockRejectedValue(new Error('boom'))

        wrapper(<AdminDashboardPage />)

        expect(await screen.findByText(/couldn't load the overview/i)).toBeInTheDocument()
        expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument()
    })

    it('renders the tokens chart as stacked series with a legend', async () => {
        wrapper(<AdminDashboardPage />)

        await screen.findByText('peak 30')
        const tokens = tokensFigure()
        for (const label of ['Input', 'Output', 'Cached']) {
            expect(within(tokens).getByText(label)).toBeInTheDocument()
        }
    })

    it('shows an instant tooltip on the tokens chart; a null day is "—", never 0', async () => {
        wrapper(<AdminDashboardPage />)

        await screen.findByText('peak 30')
        fireEvent.pointerMove(tokensFigure(), { clientX: 120, clientY: 24 })

        // Centre slot of the 2-day fixture → day 0, where every token
        // field is null: four em dashes (in/out/cached/total), no zeros.
        const tooltip = screen.getByRole('tooltip')
        expect(within(tooltip).getAllByText('—')).toHaveLength(4)
        expect(within(tooltip).queryByText('0')).toBeNull()
        // The delayed native <title> hint is fully gone.
        expect(document.querySelector('title')).toBeNull()
        expect(document.querySelector('[title]')).toBeNull()
    })

    it('overlays errors on the calls chart with a rate in the tooltip', async () => {
        wrapper(<AdminDashboardPage />)

        await screen.findByText('peak 30')
        // Centre slot of the 2-day fixture → day 0: 30 calls, 2 errored.
        fireEvent.pointerMove(callsFigure(), { clientX: 120, clientY: 24 })

        const tooltip = screen.getByRole('tooltip')
        expect(within(tooltip).getByText('Errors')).toBeInTheDocument()
        expect(within(tooltip).getByText('2')).toBeInTheDocument()
        expect(within(tooltip).getByText('Error rate')).toBeInTheDocument()
        expect(within(tooltip).getByText('6.7%')).toBeInTheDocument()
        // Red caps drawn on bars that have errors (day 0 and day 1 here).
        const svg = callsFigure().querySelector('svg')
        const caps = Array.from(svg?.querySelectorAll('rect') ?? []).filter(
            (r) => r.getAttribute('fill') === 'hsl(var(--destructive))',
        )
        expect(caps.length).toBeGreaterThan(0)
    })
})

function tokensFigure(): HTMLElement {
    const figures = Array.from(document.querySelectorAll('figure'))
    const el = figures.find((f) => f.textContent?.includes('Cached'))
    expect(el).toBeDefined()
    return el as HTMLElement
}

function callsFigure(): HTMLElement {
    const svg = Array.from(document.querySelectorAll('figure svg')).find((s) =>
        s.getAttribute('aria-label')?.startsWith('LLM calls per day'),
    )
    expect(svg).toBeDefined()
    return svg?.closest('figure') as HTMLElement
}

/** Detail-route stub that prints its pathname, so navigation tests can
 * pin exact link construction (e.g. slashed model ids). */
function LocationStub({ label }: { label: string }) {
    const location = useLocation()
    return <div>{`${label}:${location.pathname}`}</div>
}
