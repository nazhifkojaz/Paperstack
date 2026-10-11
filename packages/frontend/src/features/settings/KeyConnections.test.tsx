/**
 * Tests for "Your keys" in Settings.
 *
 * Pinned here: connecting is checked with the provider before anything is
 * stored, and a rejection is shown inline in the provider's words; a
 * connected key shows what the check found (OpenCode's plans, OpenRouter's
 * credit) and never the key; checking again and removing work, removing only
 * after a confirmation that says what happens to your picks; and the form can
 * be opened from outside, which is how a picker's "connect" row reaches it.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ApiKeyInfo } from '@/api/settings'

vi.mock('@/api/settings', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/settings')>()),
    fetchApiKeys: vi.fn(),
    connectApiKey: vi.fn(),
    recheckApiKey: vi.fn(),
    deleteApiKey: vi.fn(),
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

const settings = await import('@/api/settings')
const { KeyConnections } = await import('@/features/settings/KeyConnections')

function key(provider: ApiKeyInfo['provider'], extra: Partial<ApiKeyInfo> = {}): ApiKeyInfo {
    return {
        provider,
        key_preview: '••••3f9a',
        created_at: '2026-10-11T00:00:00Z',
        verified_at: '2026-10-11T00:00:00Z',
        plans: null,
        is_free_tier: null,
        limit_remaining: null,
        ...extra,
    }
}

function renderKeys(props: Parameters<typeof KeyConnections>[0] = {}) {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    })
    return render(
        <QueryClientProvider client={client}>
            <KeyConnections {...props} />
        </QueryClientProvider>,
    )
}

const row = (name: string) => screen.getByRole('listitem', { name: `${name} key` })

beforeEach(() => {
    vi.mocked(settings.fetchApiKeys).mockReset()
    vi.mocked(settings.fetchApiKeys).mockResolvedValue([])
    vi.mocked(settings.connectApiKey).mockReset()
    vi.mocked(settings.recheckApiKey).mockReset()
    vi.mocked(settings.deleteApiKey).mockReset()
})

describe('KeyConnections', () => {
    it('connects a key once its provider accepts it', async () => {
        vi.mocked(settings.connectApiKey).mockResolvedValue(
            key('openrouter', { limit_remaining: 4.2, is_free_tier: false }),
        )
        renderKeys()

        fireEvent.click(await within(row('OpenRouter')).findByRole('button', { name: 'Connect' }))
        vi.mocked(settings.fetchApiKeys).mockResolvedValue([key('openrouter')])
        fireEvent.change(within(row('OpenRouter')).getByLabelText('OpenRouter key'), {
            target: { value: '  sk-or-123  ' },
        })
        fireEvent.click(within(row('OpenRouter')).getByRole('button', { name: 'Check and save' }))

        await waitFor(() =>
            expect(settings.connectApiKey).toHaveBeenCalledWith('openrouter', 'sk-or-123'),
        )
        expect(await within(row('OpenRouter')).findByText('Connected')).toBeInTheDocument()
        expect(within(row('OpenRouter')).getByText(/\$4\.20 left/)).toBeInTheDocument()
        expect(screen.queryByDisplayValue(/sk-or/)).toBeNull()
    })

    it('shows a rejection inline, in the provider’s words', async () => {
        vi.mocked(settings.connectApiKey).mockRejectedValue(
            new Error("OpenCode didn't accept this key. Check you copied all of it."),
        )
        renderKeys()

        fireEvent.click(await within(row('OpenCode')).findByRole('button', { name: 'Connect' }))
        fireEvent.change(within(row('OpenCode')).getByLabelText('OpenCode key'), {
            target: { value: 'bad' },
        })
        fireEvent.click(within(row('OpenCode')).getByRole('button', { name: 'Check and save' }))

        expect(await within(row('OpenCode')).findByRole('alert')).toHaveTextContent(
            "OpenCode didn't accept this key.",
        )
        expect(within(row('OpenCode')).queryByText('Connected')).toBeNull()
    })

    it('says which OpenCode plans a key reaches', async () => {
        vi.mocked(settings.fetchApiKeys).mockResolvedValue([key('opencode', { plans: ['go'] })])
        renderKeys()

        expect(
            await within(row('OpenCode')).findByText(/Go plan\. Zen isn’t enabled on this key\./),
        ).toBeInTheDocument()
        expect(within(row('OpenCode')).getByText('••••3f9a')).toBeInTheDocument()
    })

    it('checks a key again', async () => {
        vi.mocked(settings.fetchApiKeys).mockResolvedValue([key('opencode', { plans: ['go'] })])
        vi.mocked(settings.recheckApiKey).mockResolvedValue(
            key('opencode', { plans: ['go', 'zen'] }),
        )
        renderKeys()

        fireEvent.click(
            await within(row('OpenCode')).findByRole('button', { name: 'Check again' }),
        )

        await waitFor(() => expect(settings.recheckApiKey).toHaveBeenCalledWith('opencode'))
    })

    it('removes a key only after saying what happens to your picks', async () => {
        vi.mocked(settings.fetchApiKeys).mockResolvedValue([key('openrouter')])
        vi.mocked(settings.deleteApiKey).mockResolvedValue(undefined)
        renderKeys()

        fireEvent.click(await within(row('OpenRouter')).findByRole('button', { name: 'Remove' }))
        expect(settings.deleteApiKey).not.toHaveBeenCalled()
        expect(
            within(row('OpenRouter')).getByText(/goes back to Paperstack/),
        ).toBeInTheDocument()
        fireEvent.click(within(row('OpenRouter')).getByRole('button', { name: 'Remove key' }))

        await waitFor(() => expect(settings.deleteApiKey).toHaveBeenCalledWith('openrouter'))
    })

    it('opens a row’s form from outside', async () => {
        const onExpandedChange = vi.fn()
        renderKeys({ expanded: 'opencode', onExpandedChange })

        expect(
            await within(row('OpenCode')).findByLabelText('OpenCode key'),
        ).toBeInTheDocument()
        expect(within(row('OpenCode')).getByText(/Go is meant for coding agents/)).toBeInTheDocument()

        fireEvent.click(within(row('OpenCode')).getByRole('button', { name: 'Cancel' }))
        expect(onExpandedChange).toHaveBeenCalledWith(null)
    })
})
