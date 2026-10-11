/**
 * Tests for the model catalog console.
 *
 * Pinned here: the table reads (each in-house row shows its serving chain and
 * flags ids the provider doesn't list) and the panel writes, as one PATCH of
 * only what changed. Picking a model from the other provider's group is the
 * provider move, carrying the old model over as the fallback; an id no list
 * has can still be typed; and new models are added from the same panel, an
 * OpenRouter one from OpenRouter's own catalog.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { AdminModel, ModelProvider, UpstreamModelList } from '@/api/admin'

vi.mock('@/api/admin', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/admin')>()),
    fetchAdminModels: vi.fn(),
    fetchUpstreamModels: vi.fn(),
    updateAdminModel: vi.fn(),
    createAdminModel: vi.fn(),
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

const admin = await import('@/api/admin')
const { AdminModelsPage } = await import('@/features/admin/AdminModelsPage')

function model(overrides: Partial<AdminModel> & Pick<AdminModel, 'id' | 'model_id'>): AdminModel {
    return {
        upstream_model: null,
        fallback_model: null,
        provider: 'opencode',
        label: overrides.model_id,
        description: '',
        requires_byok: false,
        enabled: true,
        min_tier: 'free',
        sort_order: 0,
        is_provider_default: false,
        supports_tools: true,
        credit_multiplier: 1,
        ...overrides,
    }
}

const CATALOG: AdminModel[] = [
    model({
        id: 'fast',
        model_id: 'paper-fast',
        label: 'PaperFast',
        description: 'Fastest responses',
        provider: 'anthropic',
        upstream_model: 'claude-haiku-5-5',
        fallback_model: 'deepseek-v4-flash',
        sort_order: 0,
        is_provider_default: true,
    }),
    model({
        id: 'balanced',
        model_id: 'paper-balanced',
        label: 'PaperBalanced',
        description: 'Balanced quality and cost',
        upstream_model: 'deepseek-v4-pro',
        credit_multiplier: 2,
        sort_order: 1,
    }),
    model({
        id: 'byok',
        model_id: 'anthropic/claude-fable-5',
        label: 'Claude Fable 5',
        provider: 'openrouter',
        requires_byok: true,
    }),
]

const LISTS: Record<ModelProvider, UpstreamModelList> = {
    opencode: {
        provider: 'opencode',
        models: [
            { id: 'deepseek-v4-flash', name: null, deprecated: false },
            { id: 'deepseek-v4-pro', name: null, deprecated: false },
            { id: 'glm-5.3', name: null, deprecated: false },
        ],
        error: null,
        // Deliberately absent from the list above: the provider retired it.
        global_fallback: 'ox-alpha-free',
    },
    anthropic: {
        provider: 'anthropic',
        models: [
            { id: 'claude-haiku-5-5', name: 'Claude Haiku 5.5', deprecated: false },
            { id: 'claude-sonnet-5-5', name: 'Claude Sonnet 5.5', deprecated: false },
        ],
        error: null,
        global_fallback: null,
    },
    openrouter: {
        provider: 'openrouter',
        models: [
            { id: 'anthropic/claude-fable-5', name: 'Anthropic: Claude Fable 5', deprecated: false },
            { id: 'openai/gpt-5.5', name: 'OpenAI: GPT-5.5', deprecated: false },
            { id: 'qwen/qwen3.7-plus', name: 'Qwen: Qwen3.7 Plus', deprecated: false },
        ],
        error: null,
        global_fallback: null,
    },
}

function renderPage() {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    })
    return render(
        <QueryClientProvider client={client}>
            <AdminModelsPage />
        </QueryClientProvider>,
    )
}

/** Opens the panel for a row once the provider lists have loaded. */
async function edit(label: string) {
    renderPage()
    await screen.findByText('Not listed')
    fireEvent.click(screen.getByRole('button', { name: `Edit ${label}` }))
    return screen.getByRole('dialog', { name: `Edit ${label}` })
}

function pick(panel: HTMLElement, field: string, option: RegExp) {
    fireEvent.click(within(panel).getByRole('combobox', { name: field }))
    fireEvent.click(screen.getByRole('option', { name: option }))
}

function save(panel: HTMLElement, name = 'Save changes') {
    fireEvent.click(within(panel).getByRole('button', { name }))
}

beforeEach(() => {
    vi.mocked(admin.fetchAdminModels).mockResolvedValue(CATALOG)
    vi.mocked(admin.fetchUpstreamModels).mockImplementation(async (p) => LISTS[p])
    vi.mocked(admin.updateAdminModel).mockReset()
    vi.mocked(admin.updateAdminModel).mockImplementation(
        async (id, patch) => ({ ...CATALOG.find((m) => m.id === id)!, ...patch }) as AdminModel,
    )
    vi.mocked(admin.createAdminModel).mockReset()
    vi.mocked(admin.createAdminModel).mockImplementation(
        async (body) => ({ ...CATALOG[0], ...body, id: 'new' }) as AdminModel,
    )
})

describe('AdminModelsPage table', () => {
    it('shows each in-house row’s serving chain and flags what the provider doesn’t list', async () => {
        renderPage()
        await screen.findByText('Not listed')

        const [inHouse, openrouter] = screen.getAllByRole('table')
        const fast = within(inHouse).getByText('PaperFast').closest('tr')!
        expect(within(fast).getByText('Claude')).toBeInTheDocument()
        expect(within(fast).getByText('claude-haiku-5-5')).toBeInTheDocument()
        expect(within(fast).getByText('deepseek-v4-flash')).toBeInTheDocument()
        expect(within(fast).queryByText('Not listed')).toBeNull()

        // No fallback of its own: the global one, which OpenCode no longer lists.
        const balanced = within(inHouse).getByText('PaperBalanced').closest('tr')!
        expect(within(balanced).getByText('ox-alpha-free')).toBeInTheDocument()
        expect(within(balanced).getByText('global')).toBeInTheDocument()
        expect(within(balanced).getByText('Not listed')).toBeInTheDocument()

        // BYOK rows have no serving chain: the user's own key answers or nothing does.
        expect(within(openrouter).getByText('anthropic/claude-fable-5')).toBeInTheDocument()
        expect(within(openrouter).queryByText('Fallback')).toBeNull()
    })

    it('flags a BYOK model OpenRouter no longer lists', async () => {
        vi.mocked(admin.fetchUpstreamModels).mockImplementation(async (p) =>
            p === 'openrouter'
                ? { ...LISTS.openrouter, models: LISTS.openrouter.models.slice(1) }
                : LISTS[p],
        )
        renderPage()

        const [, openrouter] = await screen.findAllByRole('table')
        expect(await within(openrouter).findByText('Not listed')).toBeInTheDocument()
    })
})

describe('AdminModelsPage edit panel', () => {
    it('edits the name and description, sending only what changed', async () => {
        const panel = await edit('PaperBalanced')
        expect(within(panel).getByRole('button', { name: 'Save changes' })).toBeDisabled()

        fireEvent.change(within(panel).getByLabelText('Name'), {
            target: { value: 'PaperBalanced Plus' },
        })
        fireEvent.change(within(panel).getByLabelText('Description'), {
            target: { value: 'Now with more balance' },
        })
        save(panel)

        await waitFor(() =>
            expect(admin.updateAdminModel).toHaveBeenCalledWith('balanced', {
                label: 'PaperBalanced Plus',
                description: 'Now with more balance',
            }),
        )
    })

    it('picking a Claude model moves the row, falling back to what it served before', async () => {
        const panel = await edit('PaperBalanced')

        pick(panel, 'Answered by', /^claude-sonnet-5-5/)
        expect(within(panel).getByRole('combobox', { name: 'Answered by' })).toHaveTextContent(
            'Claudeclaude-sonnet-5-5',
        )
        expect(within(panel).getByRole('combobox', { name: 'Falls back to' })).toHaveTextContent(
            'deepseek-v4-pro',
        )
        expect(within(panel).getByText(/Filled in with the model it served before/)).toBeInTheDocument()
        save(panel)

        await waitFor(() =>
            expect(admin.updateAdminModel).toHaveBeenCalledWith('balanced', {
                provider: 'anthropic',
                upstream_model: 'claude-sonnet-5-5',
                fallback_model: 'deepseek-v4-pro',
            }),
        )
    })

    it('moving back to OpenCode drops a fallback that would be the same model', async () => {
        const panel = await edit('PaperFast')

        pick(panel, 'Answered by', /^deepseek-v4-flash/)
        expect(within(panel).getByRole('combobox', { name: 'Falls back to' })).toHaveTextContent(
            'Global fallback',
        )
        save(panel)

        await waitFor(() =>
            expect(admin.updateAdminModel).toHaveBeenCalledWith('fast', {
                provider: 'opencode',
                upstream_model: 'deepseek-v4-flash',
                fallback_model: null,
            }),
        )
    })

    it('accepts an id no provider lists, and says so', async () => {
        const panel = await edit('PaperBalanced')

        fireEvent.click(within(panel).getByRole('combobox', { name: 'Answered by' }))
        fireEvent.change(screen.getByRole('searchbox', { name: 'Search models' }), {
            target: { value: 'glm-6' },
        })
        fireEvent.click(screen.getByRole('option', { name: 'Use glm-6 on OpenCode' }))

        expect(within(panel).getByText(/OpenCode doesn’t list this id/)).toBeInTheDocument()
        save(panel)
        await waitFor(() =>
            expect(admin.updateAdminModel).toHaveBeenCalledWith('balanced', {
                upstream_model: 'glm-6',
            }),
        )
    })

    it('picks from the keyboard', async () => {
        const panel = await edit('PaperBalanced')

        fireEvent.click(within(panel).getByRole('combobox', { name: 'Falls back to' }))
        const search = screen.getByRole('searchbox', { name: 'Search models' })
        fireEvent.change(search, { target: { value: 'glm' } })
        fireEvent.keyDown(search, { key: 'Enter' })

        expect(within(panel).getByRole('combobox', { name: 'Falls back to' })).toHaveTextContent(
            'glm-5.3',
        )
    })

    it('warns when the global fallback it relies on isn’t listed', async () => {
        const panel = await edit('PaperBalanced')

        expect(
            within(panel).getByText(/OpenCode doesn’t list the global fallback/),
        ).toBeInTheDocument()

        pick(panel, 'Falls back to', /^glm-5\.3/)
        expect(within(panel).queryByText(/OpenCode doesn’t list the global fallback/)).toBeNull()
    })

    it('saves credits, the paid tier and tool calling', async () => {
        const panel = await edit('PaperBalanced')

        const credits = within(panel).getByLabelText('Credits')
        fireEvent.change(credits, { target: { value: '0' } })
        expect(within(panel).getByText('Use a number from 0.01 to 9999.99.')).toBeInTheDocument()
        expect(within(panel).getByRole('button', { name: 'Save changes' })).toBeDisabled()

        fireEvent.change(credits, { target: { value: '2.5' } })
        fireEvent.click(within(panel).getByRole('switch', { name: 'Paid only' }))
        fireEvent.click(within(panel).getByRole('switch', { name: 'Tool calling' }))
        save(panel)

        await waitFor(() =>
            expect(admin.updateAdminModel).toHaveBeenCalledWith('balanced', {
                credit_multiplier: 2.5,
                min_tier: 'paid',
                supports_tools: false,
            }),
        )
    })

    it('asks before removing a model', async () => {
        const panel = await edit('PaperBalanced')

        fireEvent.click(within(panel).getByRole('button', { name: 'Remove model' }))

        expect(
            await screen.findByRole('dialog', { name: 'Remove PaperBalanced?' }),
        ).toBeInTheDocument()
    })
})

describe('AdminModelsPage add', () => {
    it('adds an in-house model', async () => {
        renderPage()
        await screen.findByText('Not listed')
        fireEvent.click(screen.getByRole('button', { name: 'Add an in-house model' }))
        const panel = screen.getByRole('dialog', { name: 'Add an in-house model' })

        fireEvent.change(within(panel).getByLabelText('Model id'), {
            target: { value: 'paper-ultra' },
        })
        fireEvent.change(within(panel).getByLabelText('Name'), {
            target: { value: 'PaperUltra' },
        })
        pick(panel, 'Answered by', /^claude-sonnet-5-5/)
        save(panel, 'Add model')

        await waitFor(() =>
            expect(admin.createAdminModel).toHaveBeenCalledWith({
                model_id: 'paper-ultra',
                provider: 'anthropic',
                upstream_model: 'claude-sonnet-5-5',
                fallback_model: null,
                requires_byok: false,
                label: 'PaperUltra',
                description: '',
                credit_multiplier: 1,
                min_tier: 'free',
                supports_tools: false,
            }),
        )
    })

    it('adds an OpenRouter model from its catalog, named from the listing', async () => {
        renderPage()
        await screen.findByText('Not listed')
        fireEvent.click(screen.getByRole('button', { name: 'Add an OpenRouter model' }))
        const panel = screen.getByRole('dialog', { name: 'Add an OpenRouter model' })

        fireEvent.click(await within(panel).findByRole('combobox', { name: 'Model' }))
        fireEvent.change(screen.getByRole('searchbox', { name: 'Search models' }), {
            target: { value: 'gpt' },
        })
        fireEvent.click(await screen.findByRole('option', { name: /^openai\/gpt-5\.5/ }))

        expect(within(panel).getByLabelText('Name')).toHaveValue('GPT-5.5')
        save(panel, 'Add model')

        await waitFor(() =>
            expect(admin.createAdminModel).toHaveBeenCalledWith({
                model_id: 'openai/gpt-5.5',
                provider: 'openrouter',
                requires_byok: true,
                label: 'GPT-5.5',
                description: '',
                supports_tools: false,
            }),
        )
        expect(admin.fetchUpstreamModels).toHaveBeenCalledWith('openrouter')
    })
})
