/**
 * Tests for the model catalog console.
 *
 * Pinned here: the table reads (each row shows its serving chain and flags ids
 * the provider doesn't list, or refused) and the panel writes, as one PATCH of
 * only what changed. Picking a model from the other provider's group is the
 * provider move, carrying the old model over as the fallback; an id no list
 * has can still be typed; a refused model can't be picked until it's allowed
 * again; and new models are added from the same panel. There is no OpenRouter
 * section: users pick those from OpenRouter's own list.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { AdminModel, ListingProvider, UpstreamModel, UpstreamModelList } from '@/api/admin'

vi.mock('@/api/admin', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/admin')>()),
    fetchAdminModels: vi.fn(),
    fetchUpstreamModels: vi.fn(),
    updateAdminModel: vi.fn(),
    createAdminModel: vi.fn(),
    forgetModelFormat: vi.fn(),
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
]

function listed(id: string, extra: Partial<UpstreamModel> = {}): UpstreamModel {
    return {
        id,
        name: null,
        deprecated: false,
        tools: null,
        format: null,
        unsupported: false,
        ...extra,
    }
}

const LISTS: Partial<Record<ListingProvider, UpstreamModelList>> = {
    opencode: {
        provider: 'opencode',
        models: [
            listed('deepseek-v4-flash'),
            listed('deepseek-v4-pro'),
            listed('glm-5.3'),
            // Refused over chat, found answering over Responses: it works.
            listed('gpt-6-luna', { format: 'responses' }),
            // Refused in every format Paperstack speaks.
            listed('omen-beta', { format: 'none', unsupported: true }),
        ],
        error: null,
        // Deliberately absent from the list above: the provider retired it.
        global_fallback: 'ox-alpha-free',
    },
    anthropic: {
        provider: 'anthropic',
        models: [
            listed('claude-haiku-5-5', { name: 'Claude Haiku 5.5' }),
            listed('claude-sonnet-5-5', { name: 'Claude Sonnet 5.5' }),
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
    await screen.findAllByText('Not listed')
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
    vi.mocked(admin.fetchUpstreamModels).mockImplementation(async (p) => LISTS[p]!)
    vi.mocked(admin.forgetModelFormat).mockReset()
    vi.mocked(admin.forgetModelFormat).mockResolvedValue(undefined)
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

        const [inHouse] = screen.getAllByRole('table')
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

        // One catalog: models on people's own keys aren't catalogued at all.
        expect(screen.getAllByRole('table')).toHaveLength(1)
        expect(screen.getByText(/pick those from the provider’s own list/)).toBeInTheDocument()
    })

    it('flags a model OpenCode refused in every format', async () => {
        vi.mocked(admin.fetchAdminModels).mockResolvedValue([
            ...CATALOG,
            model({ id: 'omen', model_id: 'paper-omen', label: 'PaperOmen', upstream_model: 'omen-beta', sort_order: 2 }),
        ])
        renderPage()

        const row = (await screen.findByText('PaperOmen')).closest('tr')!
        expect(await within(row).findByText('Refused')).toBeInTheDocument()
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

const LUNA = model({
    id: 'luna',
    model_id: 'paper-luna',
    label: 'PaperLuna',
    upstream_model: 'gpt-6-luna',
    sort_order: 2,
})
const OMEN = model({
    id: 'omen',
    model_id: 'paper-omen',
    label: 'PaperOmen',
    upstream_model: 'omen-beta',
    sort_order: 3,
})

describe('AdminModelsPage wire formats', () => {
    it('tags a model spoken to over another format, quietly', async () => {
        vi.mocked(admin.fetchAdminModels).mockResolvedValue([...CATALOG, LUNA])
        renderPage()
        const row = (await screen.findByText('PaperLuna')).closest('tr')!

        const tag = within(row).getByText('Responses')
        expect(tag.closest('[title]')).toHaveAttribute(
            'title',
            'OpenCode serves this model over OpenAI’s Responses API, not chat.',
        )
        expect(within(row).queryByText('Refused')).not.toBeInTheDocument()
    })

    it('offers a model on another format in the picker, badged', async () => {
        const panel = await edit('PaperBalanced')

        fireEvent.click(within(panel).getByRole('combobox', { name: 'Answered by' }))
        const luna = screen.getByRole('option', { name: /^gpt-6-luna/ })
        expect(luna).not.toHaveAttribute('aria-disabled', 'true')
        expect(luna).toHaveTextContent('Responses')
    })

    it('explains in the panel how a model is spoken to', async () => {
        vi.mocked(admin.fetchAdminModels).mockResolvedValue([...CATALOG, LUNA])
        const panel = await edit('PaperLuna')

        expect(
            within(panel).getByText(/serves this model over OpenAI’s Responses API rather than chat/),
        ).toBeInTheDocument()
        expect(within(panel).queryByRole('button', { name: 'Detect again' })).toBeNull()
    })
})

describe('AdminModelsPage refused models', () => {
    it('can’t be picked', async () => {
        vi.mocked(admin.fetchAdminModels).mockResolvedValue([...CATALOG, OMEN])
        const panel = await edit('PaperBalanced')

        fireEvent.click(within(panel).getByRole('combobox', { name: 'Answered by' }))
        const refused = screen.getByRole('option', { name: /^omen-beta/ })
        expect(refused).toHaveAttribute('aria-disabled', 'true')
        expect(refused).toHaveTextContent('Refused in every format')
        fireEvent.click(refused)
        // Nothing picked, and the list stays open (so the panel behind it is
        // hidden from the accessibility tree, as a modal picker should be).
        expect(screen.getByRole('listbox')).toBeInTheDocument()
        expect(
            within(panel).getByRole('combobox', { name: 'Answered by', hidden: true }),
        ).toHaveTextContent('deepseek-v4-pro')
    })

    it('explains a refused model in the panel and detects it again', async () => {
        vi.mocked(admin.fetchAdminModels).mockResolvedValue([...CATALOG, OMEN])
        const panel = await edit('PaperOmen')

        expect(within(panel).getByText(/in every format/)).toBeInTheDocument()
        fireEvent.click(within(panel).getByRole('button', { name: 'Detect again' }))

        await waitFor(() =>
            expect(admin.forgetModelFormat).toHaveBeenCalledWith('opencode-go', 'omen-beta'),
        )
    })
})

describe('AdminModelsPage add', () => {
    it('adds a model', async () => {
        renderPage()
        await screen.findByText('Not listed')
        fireEvent.click(screen.getByRole('button', { name: 'Add a model' }))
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
                label: 'PaperUltra',
                description: '',
                credit_multiplier: 1,
                min_tier: 'free',
                supports_tools: false,
            }),
        )
    })
})
