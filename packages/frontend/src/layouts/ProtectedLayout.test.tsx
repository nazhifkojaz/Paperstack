import { describe, it, expect, vi, beforeEach } from 'vitest'
import { act, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { ProtectedLayout } from './ProtectedLayout'
import { useAuthStore } from '@/stores/authStore'
import type { User } from '@/types/user'
import * as profileApi from '@/api/profile'

vi.mock('@/api/profile', () => ({ fetchCurrentUser: vi.fn() }))

const baseUser = (overrides: Partial<User> = {}): User => ({
    id: 'u1',
    storage_provider: 'github',
    role: 'user',
    tier: 'free',
    ...overrides,
})

function renderAt(path: string) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false, gcTime: 0 } },
    })
    return render(
        <QueryClientProvider client={queryClient}>
            <MemoryRouter initialEntries={[path]}>
                <Routes>
                    <Route element={<ProtectedLayout />}>
                        <Route path="/library" element={<div>LIBRARY</div>} />
                        <Route path="/welcome" element={<div>WELCOME</div>} />
                    </Route>
                    <Route path="/login" element={<div>LOGIN</div>} />
                </Routes>
            </MemoryRouter>
        </QueryClientProvider>,
    )
}

describe('ProtectedLayout', () => {
    beforeEach(() => {
        vi.clearAllMocks()
        useAuthStore.setState({ user: null, accessToken: null, refreshToken: null })
    })

    it('sends an unauthenticated visitor to login', () => {
        renderAt('/library')
        expect(screen.getByText('LOGIN')).toBeInTheDocument()
    })

    it('sends an incomplete profile to welcome', () => {
        useAuthStore.setState({
            accessToken: 't',
            user: baseUser({ profile_completed: false }),
        })
        renderAt('/library')
        expect(screen.getByText('WELCOME')).toBeInTheDocument()
    })

    it('lets a completed profile into the library', () => {
        useAuthStore.setState({
            accessToken: 't',
            user: baseUser({ profile_completed: true, username: 'alice' }),
        })
        renderAt('/library')
        expect(screen.getByText('LIBRARY')).toBeInTheDocument()
    })

    it('bounces a completed profile away from welcome', () => {
        useAuthStore.setState({
            accessToken: 't',
            user: baseUser({ profile_completed: true, username: 'alice' }),
        })
        renderAt('/welcome')
        expect(screen.getByText('LIBRARY')).toBeInTheDocument()
    })

    it('keeps an incomplete profile on welcome without looping', () => {
        useAuthStore.setState({
            accessToken: 't',
            user: baseUser({ profile_completed: false }),
        })
        renderAt('/welcome')
        expect(screen.getByText('WELCOME')).toBeInTheDocument()
    })

    describe('a store persisted before signup shipped', () => {
        // profile_completed is absent from such a store. Reading `undefined`
        // as false would pin a finished user to /welcome forever; reading it
        // as truthy would let an unfinished one into the library. It has to
        // mean "ask the server".

        it('does not redirect while it is resolving', () => {
            useAuthStore.setState({ accessToken: 't', user: baseUser() })
            vi.mocked(profileApi.fetchCurrentUser).mockReturnValue(new Promise(() => {}))

            renderAt('/library')

            expect(screen.queryByText('WELCOME')).not.toBeInTheDocument()
            expect(screen.queryByText('LIBRARY')).not.toBeInTheDocument()
            expect(screen.getByText(/loading your library/i)).toBeInTheDocument()
        })

        it('admits the user when the server says setup is done', async () => {
            useAuthStore.setState({ accessToken: 't', user: baseUser() })
            vi.mocked(profileApi.fetchCurrentUser).mockResolvedValue(
                baseUser({ profile_completed: true, username: 'alice' }),
            )

            renderAt('/library')

            expect(await screen.findByText('LIBRARY')).toBeInTheDocument()
        })

        it('sends the user to welcome when the server says setup is pending', async () => {
            useAuthStore.setState({ accessToken: 't', user: baseUser() })
            vi.mocked(profileApi.fetchCurrentUser).mockResolvedValue(
                baseUser({ profile_completed: false }),
            )

            renderAt('/library')

            expect(await screen.findByText('WELCOME')).toBeInTheDocument()
        })

        it('writes the fetched user back to the store', async () => {
            useAuthStore.setState({ accessToken: 't', user: baseUser() })
            vi.mocked(profileApi.fetchCurrentUser).mockResolvedValue(
                baseUser({ profile_completed: true, username: 'alice' }),
            )

            renderAt('/library')

            await waitFor(() => {
                expect(useAuthStore.getState().user?.username).toBe('alice')
            })
        })

        it('lets the user out of welcome the moment the store says setup is done', async () => {
            // The bug this pins: `data ?? user` preferred the cached /auth/me,
            // which still reads `profile_completed: false` after setup, over
            // the store ProfileSetupPage had just written. A user who finished
            // signup was bounced back to /welcome, and submitting again only
            // earned a 409 — a reload was the only way out.
            useAuthStore.setState({ accessToken: 't', user: baseUser() })
            vi.mocked(profileApi.fetchCurrentUser).mockResolvedValue(
                baseUser({ profile_completed: false }),
            )

            renderAt('/library')
            expect(await screen.findByText('WELCOME')).toBeInTheDocument()

            act(() => {
                useAuthStore
                    .getState()
                    .setUser(baseUser({ profile_completed: true, username: 'alice' }))
            })

            expect(await screen.findByText('LIBRARY')).toBeInTheDocument()
        })

        it('offers a retry rather than the signup screen when the server is unreachable', async () => {
            // An established account with an unknown flag must not be dumped
            // onto a signup form it cannot submit.
            useAuthStore.setState({ accessToken: 't', user: baseUser() })
            vi.mocked(profileApi.fetchCurrentUser).mockRejectedValue(new Error('offline'))

            renderAt('/library')

            expect(
                await screen.findByRole('button', { name: /try again/i }, { timeout: 5000 }),
            ).toBeInTheDocument()
            expect(screen.queryByText('WELCOME')).not.toBeInTheDocument()
            expect(screen.queryByText('LIBRARY')).not.toBeInTheDocument()
        })

        it('does not refetch once the flag is known', () => {
            useAuthStore.setState({
                accessToken: 't',
                user: baseUser({ profile_completed: true }),
            })
            renderAt('/library')
            expect(profileApi.fetchCurrentUser).not.toHaveBeenCalled()
        })
    })
})
