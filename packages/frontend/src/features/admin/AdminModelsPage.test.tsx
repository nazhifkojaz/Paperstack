/**
 * Tests for the model catalog console.
 *
 * Pinned here: OpenCode and Claude rows share one in-house table, each with
 * its serving chain (model, then fallback); moving a row between providers is
 * one edit that carries the new upstream and the fallback together, prefilled
 * so the fallback is what the row served before; the fallback edits and
 * clears inline; and the tier is editable after creation.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { AdminModel } from '@/api/admin'

vi.mock('@/api/admin', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/admin')>()),
    fetchAdminModels: vi.fn(),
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
        upstream_model: 'deepseek-v4-pro',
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

beforeEach(() => {
    vi.mocked(admin.fetchAdminModels).mockResolvedValue(CATALOG)
    vi.mocked(admin.updateAdminModel).mockReset()
    vi.mocked(admin.updateAdminModel).mockImplementation(
        async (id, patch) => ({ ...CATALOG.find((m) => m.id === id)!, ...patch }) as AdminModel,
    )
})

describe('AdminModelsPage', () => {
    it('lists OpenCode and Claude rows together, each with its serving chain', async () => {
        renderPage()
        await screen.findByText('paper-fast')

        const [inHouse, openrouter] = screen.getAllByRole('table')
        expect(within(inHouse).getByText('paper-balanced')).toBeInTheDocument()
        expect(within(inHouse).getByText('Claude')).toBeInTheDocument()
        expect(within(inHouse).getByText('OpenCode')).toBeInTheDocument()
        expect(within(inHouse).getByLabelText('Upstream model for PaperFast')).toHaveValue(
            'claude-haiku-5-5',
        )
        expect(within(inHouse).getByLabelText('Fallback model for PaperFast')).toHaveValue(
            'deepseek-v4-flash',
        )
        // BYOK rows have no fallback: the user's own key answers or nothing does.
        expect(within(openrouter).getByText('anthropic/claude-fable-5')).toBeInTheDocument()
        expect(within(openrouter).queryByLabelText(/Fallback model for/)).toBeNull()
    })

    it('moves a model to Claude in one edit, falling back to what it served before', async () => {
        renderPage()
        fireEvent.click(await screen.findByRole('button', { name: 'Move to Claude' }))

        const dialog = screen.getByRole('dialog')
        expect(
            within(dialog).getByRole('heading', { name: 'Move PaperBalanced to Claude' }),
        ).toBeInTheDocument()
        expect(within(dialog).getByLabelText('Falls back to')).toHaveValue('deepseek-v4-pro')
        const submit = within(dialog).getByRole('button', { name: 'Move to Claude' })
        // No half-moves: the provider can't change until the new model is named.
        expect(submit).toBeDisabled()

        fireEvent.change(within(dialog).getByLabelText('Claude model'), {
            target: { value: 'claude-haiku-5-5' },
        })
        fireEvent.click(submit)

        await waitFor(() =>
            expect(admin.updateAdminModel).toHaveBeenCalledWith('balanced', {
                provider: 'anthropic',
                upstream_model: 'claude-haiku-5-5',
                fallback_model: 'deepseek-v4-pro',
            }),
        )
    })

    it('moving back to OpenCode serves the old fallback', async () => {
        renderPage()
        fireEvent.click(await screen.findByRole('button', { name: 'Move to OpenCode' }))

        const dialog = screen.getByRole('dialog')
        expect(within(dialog).getByLabelText('OpenCode model')).toHaveValue('deepseek-v4-flash')
        expect(within(dialog).getByLabelText('Falls back to')).toHaveValue('')
        fireEvent.click(within(dialog).getByRole('button', { name: 'Move to OpenCode' }))

        await waitFor(() =>
            expect(admin.updateAdminModel).toHaveBeenCalledWith('fast', {
                provider: 'opencode',
                upstream_model: 'deepseek-v4-flash',
                fallback_model: null,
            }),
        )
    })

    it('edits a fallback inline, and clearing it restores the global one', async () => {
        renderPage()

        const balanced = await screen.findByLabelText('Fallback model for PaperBalanced')
        fireEvent.change(balanced, { target: { value: 'glm-5.3' } })
        fireEvent.blur(balanced)
        await waitFor(() =>
            expect(admin.updateAdminModel).toHaveBeenCalledWith('balanced', {
                fallback_model: 'glm-5.3',
            }),
        )

        const fast = screen.getByLabelText('Fallback model for PaperFast')
        fireEvent.change(fast, { target: { value: '' } })
        fireEvent.blur(fast)
        await waitFor(() =>
            expect(admin.updateAdminModel).toHaveBeenCalledWith('fast', { fallback_model: null }),
        )
    })

    it('restricts a model to the paid tier after creation', async () => {
        renderPage()

        fireEvent.click(
            await screen.findByRole('switch', { name: 'Paid tier only for PaperBalanced' }),
        )

        await waitFor(() =>
            expect(admin.updateAdminModel).toHaveBeenCalledWith('balanced', { min_tier: 'paid' }),
        )
    })
})
