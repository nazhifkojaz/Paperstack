/**
 * Tests for the model picks in Settings.
 *
 * Pinned here: each pick chooses from one list grouped by who pays, and the
 * choice saves its source with it (there's no separate key switch); the line
 * under a pick says who pays; Paperstack models show their credit cost and
 * paid-only ones are locked for free users; a model known not to work can't
 * be picked; a provider you haven't connected invites you to, with the right
 * reason; any id can be typed on a connected provider; and a failed save
 * puts the old pick back.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ApiKeyInfo, LLMPreferences, SourceGroup, SourceModel } from '@/api/settings'
import type { User } from '@/types/user'

vi.mock('@/api/settings', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/settings')>()),
    fetchModelSources: vi.fn(),
    fetchLLMPreferences: vi.fn(),
    updateLLMPreferences: vi.fn(),
    fetchApiKeys: vi.fn(),
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

const settings = await import('@/api/settings')
const { toast } = await import('sonner')
const { useAuthStore } = await import('@/stores/authStore')
const { ModelChoices } = await import('@/features/settings/ModelChoices')

function source(id: string, extra: Partial<SourceModel> = {}): SourceModel {
    return {
        id,
        label: null,
        description: null,
        credit_multiplier: null,
        paid_only: false,
        tools: null,
        unsupported: false,
        deprecated: false,
        ...extra,
    }
}

const SOURCES: SourceGroup[] = [
    {
        source: 'paperstack',
        connected: true,
        model_count: 3,
        error: null,
        models: [
            source('paper-fast', { label: 'PaperFast', credit_multiplier: 1 }),
            source('paper-balanced', { label: 'PaperBalanced', credit_multiplier: 2 }),
            source('paper-smart', { label: 'PaperSmart', credit_multiplier: 5, paid_only: true }),
        ],
    },
    {
        source: 'openrouter',
        connected: true,
        model_count: 1,
        error: null,
        models: [source('openai/gpt-5.5', { label: 'OpenAI: GPT-5.5', tools: true })],
    },
    {
        source: 'opencode-go',
        connected: true,
        model_count: 2,
        error: null,
        models: [source('glm-5.3'), source('gpt-6-luna', { unsupported: true })],
    },
    { source: 'opencode-zen', connected: false, model_count: 87, error: null, models: [] },
]

const KEYS: ApiKeyInfo[] = [
    {
        provider: 'openrouter',
        key_preview: '••••3f9a',
        created_at: '2026-10-11T00:00:00Z',
        verified_at: '2026-10-11T00:00:00Z',
        plans: null,
        is_free_tier: null,
        limit_remaining: null,
    },
    {
        provider: 'opencode',
        key_preview: '••••77aa',
        created_at: '2026-10-11T00:00:00Z',
        verified_at: '2026-10-11T00:00:00Z',
        plans: ['go'],
        is_free_tier: null,
        limit_remaining: null,
    },
]

const PREFS: LLMPreferences = {
    conversation: { source: 'paperstack', model: 'paper-fast' },
    analysis: { source: 'paperstack', model: null },
}

function renderChoices(props: Parameters<typeof ModelChoices>[0] = {}) {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    })
    return render(
        <QueryClientProvider client={client}>
            <ModelChoices {...props} />
        </QueryClientProvider>,
    )
}

async function openPicker(name: string) {
    const trigger = await screen.findByRole('combobox', { name })
    await waitFor(() => expect(trigger).not.toHaveTextContent('Pick a model'))
    fireEvent.click(trigger)
    return screen.getByRole('listbox')
}

beforeEach(() => {
    useAuthStore.setState({ user: { id: 'u1', tier: 'free' } as unknown as User })
    vi.mocked(settings.fetchModelSources).mockResolvedValue(SOURCES)
    vi.mocked(settings.fetchLLMPreferences).mockResolvedValue(PREFS)
    vi.mocked(settings.fetchApiKeys).mockResolvedValue(KEYS)
    vi.mocked(settings.updateLLMPreferences).mockReset()
    vi.mocked(settings.updateLLMPreferences).mockImplementation(async (update) => ({
        ...PREFS,
        ...Object.fromEntries(
            Object.entries(update).map(([k, v]) => [k, v ?? { source: 'paperstack', model: null }]),
        ),
    }))
    vi.mocked(toast.error).mockReset()
})

describe('ModelChoices', () => {
    it('shows each pick with who pays for it', async () => {
        renderChoices()

        const chat = await screen.findByRole('combobox', { name: 'Chat and explain' })
        await waitFor(() => expect(chat).toHaveTextContent('PaperFast'))
        expect(chat).toHaveTextContent('1× credits')
        const analysis = screen.getByRole('combobox', { name: 'Highlights and summaries' })
        expect(analysis).toHaveTextContent('Paperstack default')
        expect(screen.getAllByText('Uses your daily credits.')).toHaveLength(2)
    })

    it('picking a model on your key saves the key with the pick', async () => {
        renderChoices()
        const list = await openPicker('Chat and explain')

        fireEvent.click(within(list).getByRole('option', { name: /^openai\/gpt-5\.5/ }))

        await waitFor(() =>
            expect(settings.updateLLMPreferences).toHaveBeenCalledWith({
                conversation: { source: 'openrouter', model: 'openai/gpt-5.5' },
            }),
        )
        expect(
            await screen.findByText('Billed to your OpenRouter key. No credits used.'),
        ).toBeInTheDocument()
        // OpenRouter's "Vendor: Model" name, without the vendor the id already has.
        expect(screen.getByRole('combobox', { name: 'Chat and explain' })).toHaveTextContent(
            'OpenRouteropenai/gpt-5.5GPT-5.5',
        )
    })

    it('groups the list by who pays, Paperstack first', async () => {
        renderChoices()
        const list = await openPicker('Chat and explain')

        const groups = within(list)
            .getAllByRole('group')
            .map((g) => g.getAttribute('aria-label'))
        expect(groups).toEqual(['Paperstack', 'OpenRouter', 'OpenCode Go', 'OpenCode Zen'])
        expect(within(list).getByText('your daily credits')).toBeInTheDocument()
        expect(within(list).getByText('your balance')).toBeInTheDocument()
    })

    it('locks paid-only models for a free user, and models that don’t work here', async () => {
        renderChoices()
        const list = await openPicker('Chat and explain')

        const smart = within(list).getByRole('option', { name: /^PaperSmart/ })
        expect(smart).toHaveAttribute('aria-disabled', 'true')
        expect(smart).toHaveTextContent('Paid plan')
        const luna = within(list).getByRole('option', { name: /^gpt-6-luna/ })
        expect(luna).toHaveAttribute('aria-disabled', 'true')
        expect(luna).toHaveTextContent('Doesn’t work here yet')

        fireEvent.click(luna)
        expect(settings.updateLLMPreferences).not.toHaveBeenCalled()
    })

    it('a paid user can pick a paid-only model', async () => {
        useAuthStore.setState({ user: { id: 'u1', tier: 'paid' } as unknown as User })
        renderChoices()
        const list = await openPicker('Chat and explain')

        expect(within(list).getByRole('option', { name: /^PaperSmart/ })).not.toHaveAttribute(
            'aria-disabled',
        )
    })

    it('invites you to reach a source your key doesn’t cover yet', async () => {
        const onConnect = vi.fn()
        renderChoices({ onConnect })
        const list = await openPicker('Highlights and summaries')

        fireEvent.click(
            within(list).getByRole('button', { name: /has no Zen balance/ }),
        )

        expect(onConnect).toHaveBeenCalledWith('opencode')
        expect(screen.queryByRole('listbox')).toBeNull()
    })

    it('invites you to connect a provider you have no key for', async () => {
        vi.mocked(settings.fetchApiKeys).mockResolvedValue([KEYS[0]])
        vi.mocked(settings.fetchModelSources).mockResolvedValue(
            SOURCES.map((g) =>
                g.source === 'opencode-go' ? { ...g, connected: false, models: [] } : g,
            ),
        )
        renderChoices()
        const list = await openPicker('Chat and explain')

        expect(
            within(list).getByRole('button', {
                name: 'Connect your OpenCode key to choose from 87 models',
            }),
        ).toBeInTheDocument()
    })

    it('accepts an id the provider’s list doesn’t have yet', async () => {
        renderChoices()
        await openPicker('Chat and explain')
        fireEvent.change(screen.getByRole('searchbox', { name: 'Search models' }), {
            target: { value: 'vendor/brand-new' },
        })

        fireEvent.click(screen.getByRole('option', { name: 'Use vendor/brand-new on OpenRouter' }))

        await waitFor(() =>
            expect(settings.updateLLMPreferences).toHaveBeenCalledWith({
                conversation: { source: 'openrouter', model: 'vendor/brand-new' },
            }),
        )
    })

    it('goes back to the Paperstack default', async () => {
        renderChoices()
        const list = await openPicker('Chat and explain')

        fireEvent.click(within(list).getByRole('option', { name: 'Paperstack default' }))

        await waitFor(() =>
            expect(settings.updateLLMPreferences).toHaveBeenCalledWith({ conversation: null }),
        )
    })

    it('puts the old pick back when the save fails', async () => {
        vi.mocked(settings.updateLLMPreferences).mockRejectedValue(
            new Error('Connect your OpenRouter key in Settings first.'),
        )
        renderChoices()
        const list = await openPicker('Chat and explain')

        fireEvent.click(within(list).getByRole('option', { name: /^openai\/gpt-5\.5/ }))

        await waitFor(() =>
            expect(toast.error).toHaveBeenCalledWith(
                'Connect your OpenRouter key in Settings first.',
            ),
        )
        expect(screen.getByRole('combobox', { name: 'Chat and explain' })).toHaveTextContent(
            'PaperFast',
        )
    })

    it('can show the analysis pick alone', async () => {
        renderChoices({ only: 'analysis' })

        expect(
            await screen.findByRole('combobox', { name: 'Highlights and summaries' }),
        ).toBeInTheDocument()
        expect(screen.queryByRole('combobox', { name: 'Chat and explain' })).toBeNull()
    })
})
