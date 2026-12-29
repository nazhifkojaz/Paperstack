/**
 * Tests for the Settings dialog's AI area as a whole.
 *
 * Pinned here: the old App key / BYOK switch is gone, the two picks and the
 * keys list are both there, and a picker's "connect" row opens that
 * provider's key form below.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { SourceGroup } from '@/api/settings'
import type { User } from '@/types/user'

vi.mock('@/api/settings', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/settings')>()),
    fetchConnectedAccounts: vi.fn(),
    fetchModelSources: vi.fn(),
    fetchLLMPreferences: vi.fn(),
    updateLLMPreferences: vi.fn(),
    fetchApiKeys: vi.fn(),
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

const settings = await import('@/api/settings')
const { useAuthStore } = await import('@/stores/authStore')
const { useOnboardingStore } = await import('@/stores/onboardingStore')
const { SettingsDialog } = await import('@/features/settings/SettingsDialog')

const SOURCES: SourceGroup[] = [
    {
        source: 'paperstack',
        connected: true,
        model_count: 1,
        error: null,
        models: [
            {
                id: 'paper-fast',
                label: 'PaperFast',
                description: null,
                credit_multiplier: 1,
                paid_only: false,
                tools: true,
                unsupported: false,
                deprecated: false,
            },
        ],
    },
    { source: 'openrouter', connected: false, model_count: 458, error: null, models: [] },
    { source: 'opencode-go', connected: false, model_count: 45, error: null, models: [] },
    { source: 'opencode-zen', connected: false, model_count: 87, error: null, models: [] },
]

beforeEach(() => {
    useAuthStore.setState({
        user: {
            id: 'u1',
            tier: 'free',
            storage_provider: 'github',
            username: 'reader',
            display_name: 'Reader',
        } as unknown as User,
    })
    useOnboardingStore.setState({ hasSeenSettingsOnboarding: true })
    vi.mocked(settings.fetchConnectedAccounts).mockResolvedValue([])
    vi.mocked(settings.fetchModelSources).mockResolvedValue(SOURCES)
    vi.mocked(settings.fetchLLMPreferences).mockResolvedValue({
        conversation: { source: 'paperstack', model: 'paper-fast' },
        analysis: { source: 'paperstack', model: 'paper-fast' },
    })
    vi.mocked(settings.fetchApiKeys).mockResolvedValue([])
})

// A closing dialog sends one more event from a timer. Without waiting for it, the
// last test can finish, and take its browser away, before that happens.
afterEach(async () => {
    cleanup()
    await new Promise((resolve) => setTimeout(resolve, 0))
})

function renderDialog() {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    })
    return render(
        <QueryClientProvider client={client}>
            <SettingsDialog open onOpenChange={() => {}} />
        </QueryClientProvider>,
    )
}

describe('SettingsDialog AI area', () => {
    it('has the two picks and your keys, and no key switch', async () => {
        renderDialog()

        expect(
            await screen.findByRole('combobox', { name: 'Chat and explain' }),
        ).toBeInTheDocument()
        expect(screen.getByRole('combobox', { name: 'Highlights and summaries' })).toBeInTheDocument()
        expect(screen.getByRole('listitem', { name: 'OpenRouter key' })).toBeInTheDocument()
        expect(screen.getByRole('listitem', { name: 'OpenCode key' })).toBeInTheDocument()
        expect(screen.queryByText('Key source')).toBeNull()
        expect(screen.queryByText('BYOK key')).toBeNull()
    })

    it('a picker’s connect row opens that provider’s key form', async () => {
        renderDialog()

        fireEvent.click(await screen.findByRole('combobox', { name: 'Chat and explain' }))
        fireEvent.click(
            await screen.findByRole('button', {
                name: 'Connect your OpenRouter key to choose from 458 models',
            }),
        )

        const openrouter = screen.getByRole('listitem', { name: 'OpenRouter key' })
        expect(within(openrouter).getByLabelText('OpenRouter key')).toBeInTheDocument()
        expect(
            within(screen.getByRole('listitem', { name: 'OpenCode key' })).queryByLabelText(
                'OpenCode key',
            ),
        ).toBeNull()
    })
})

describe('SettingsDialog storage', () => {
    it('offers a choice while PDFs are stored with GitHub or Google', async () => {
        renderDialog()
        expect(await screen.findByText('Active')).toBeInTheDocument()
        expect(screen.getByText(/Choose where new PDFs are stored/)).toBeInTheDocument()
    })

    it('says so when Paperstack stores them', async () => {
        const { user } = useAuthStore.getState()
        useAuthStore.setState({ user: { ...user!, files_hosted: true } })
        renderDialog()
        expect(await screen.findByText(/Paperstack stores the PDFs you add/)).toBeInTheDocument()
        expect(screen.queryByText('Active')).toBeNull()
    })
})
