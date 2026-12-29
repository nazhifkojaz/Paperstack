import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { FileCopyStatus } from '@/api/admin'

vi.mock('@/api/admin', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/admin')>()),
    fetchFileCopyStatus: vi.fn(),
    startFileCopy: vi.fn(),
    stopFileCopy: vi.fn(),
}))

const admin = await import('@/api/admin')
const { AdminFilesPage } = await import('./AdminFilesPage')

const IDLE: FileCopyStatus = {
    configured: true,
    stored: 4,
    remaining: 12,
    active: 0,
    problems: [{ reason: 'login', papers: 3, users: 2 }],
}

function renderPage(status: Partial<FileCopyStatus> = {}) {
    vi.mocked(admin.fetchFileCopyStatus).mockResolvedValue({ ...IDLE, ...status })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
        <QueryClientProvider client={client}>
            <AdminFilesPage />
        </QueryClientProvider>,
    )
}

describe('AdminFilesPage', () => {
    beforeEach(() => vi.clearAllMocks())

    it('shows the counts, and why papers could not be copied', async () => {
        renderPage()
        expect(await screen.findByText('12')).toBeInTheDocument()
        expect(screen.getByText(/owner has to sign in again/)).toBeInTheDocument()
    })

    it('starts with the chosen papers, then offers to stop', async () => {
        vi.mocked(admin.startFileCopy).mockResolvedValue({ ...IDLE, active: 12 })
        vi.mocked(admin.stopFileCopy).mockResolvedValue(IDLE)
        renderPage()
        await screen.findByText('12')

        fireEvent.click(screen.getByRole('button', { name: 'Copy only mine' }))
        fireEvent.click(await screen.findByRole('button', { name: 'Stop' }))

        expect(vi.mocked(admin.startFileCopy).mock.calls[0][0]).toBe('mine')
        await waitFor(() => expect(admin.stopFileCopy).toHaveBeenCalled())
        expect(await screen.findByRole('button', { name: 'Copy everyone’s' })).toBeEnabled()
    })

    it('cannot start before the storage is set up', async () => {
        renderPage({ configured: false })
        expect(await screen.findByText(/isn’t set up on this server/)).toBeInTheDocument()
        expect(screen.getByRole('button', { name: 'Copy everyone’s' })).toBeDisabled()
    })
})
