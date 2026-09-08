import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { ProfileSetupPage } from './ProfileSetupPage'
import { useAuthStore } from '@/stores/authStore'
import { ApiError } from '@/api/client'
import type { User } from '@/types/user'
import * as profileApi from '@/api/profile'

const navigate = vi.fn()
vi.mock('react-router-dom', async () => ({
    ...(await vi.importActual<typeof import('react-router-dom')>('react-router-dom')),
    useNavigate: () => navigate,
}))
vi.mock('@/api/profile', () => ({
    checkUsername: vi.fn(),
    setupProfile: vi.fn(),
    fetchCurrentUser: vi.fn(),
}))

const baseUser = (overrides: Partial<User> = {}): User => ({
    id: 'u1',
    storage_provider: 'github',
    role: 'user',
    tier: 'free',
    ...overrides,
})

function typeInto(el: HTMLElement, value: string) {
    fireEvent.change(el, { target: { value } })
}

function addSubject(value: string) {
    const field = screen.getByLabelText('Subjects')
    fireEvent.change(field, { target: { value } })
    fireEvent.keyDown(field, { key: 'Enter' })
}

function renderPage() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } },
    })
    return render(
        <QueryClientProvider client={queryClient}>
            <MemoryRouter>
                <ProfileSetupPage />
            </MemoryRouter>
        </QueryClientProvider>,
    )
}

describe('ProfileSetupPage', () => {
    beforeEach(() => {
        vi.clearAllMocks()
        useAuthStore.setState({ user: baseUser(), accessToken: 't', refreshToken: null })
        vi.mocked(profileApi.checkUsername).mockResolvedValue({
            username: 'alice',
            available: true,
            reason: null,
        })
        // The default 409 is a lost race, not a finished profile.
        vi.mocked(profileApi.fetchCurrentUser).mockResolvedValue(
            baseUser({ profile_completed: false }),
        )
    })

    it('does not prefill a machine-assigned handle', () => {
        // The migration hands `user-<hex12>` to a row it cannot derive a name
        // from, and a new account is minted one at insert. Neither is a
        // suggestion, so proposing it as though the user had picked it is
        // worse than an empty field.
        useAuthStore.setState({ user: baseUser({ username: 'user-3f9a2b1c8e4d' }) })
        renderPage()
        expect(screen.getByLabelText('Handle')).toHaveValue('')
    })

    it('prefills the handle the migration assigned', () => {
        useAuthStore.setState({ user: baseUser({ username: 'assigned-one' }) })
        renderPage()
        expect(screen.getByLabelText('Handle')).toHaveValue('assigned-one')
    })

    it('normalises the handle as the user types', async () => {
        renderPage()
        typeInto(screen.getByLabelText('Handle'), 'AliceSmith')
        expect(screen.getByLabelText('Handle')).toHaveValue('alicesmith')
    })

    it('reports a too-short handle without calling the server', async () => {
        renderPage()
        typeInto(screen.getByLabelText('Handle'), 'ab')
        expect(await screen.findByText(/at least 3 characters/i)).toBeInTheDocument()
        // Wait past the 400ms debounce: the point is that no request is made
        // at all, not merely that none has been made yet.
        await new Promise((r) => setTimeout(r, 600))
        expect(profileApi.checkUsername).not.toHaveBeenCalled()
    })

    it('submits with only a handle', async () => {
        vi.mocked(profileApi.setupProfile).mockResolvedValue(
            baseUser({ username: 'alice', profile_completed: true }),
        )
        renderPage()

        typeInto(screen.getByLabelText('Handle'), 'alice')
        fireEvent.click(screen.getByRole('button', { name: /save card/i }))

        await waitFor(() => expect(profileApi.setupProfile).toHaveBeenCalled())
        // First argument only: TanStack Query passes a mutation context as the
        // second, which is not part of this contract.
        expect(vi.mocked(profileApi.setupProfile).mock.calls[0][0]).toEqual({
            username: 'alice',
            display_name: null,
            affiliation: null,
            research_interests: [],
        })
    })

    it('navigates to the library and stores the user on success', async () => {
        const saved = baseUser({ username: 'alice', profile_completed: true })
        vi.mocked(profileApi.setupProfile).mockResolvedValue(saved)
        renderPage()

        typeInto(screen.getByLabelText('Handle'), 'alice')
        fireEvent.click(screen.getByRole('button', { name: /save card/i }))

        await waitFor(() => {
            expect(navigate).toHaveBeenCalledWith('/library', { replace: true })
        })
        expect(useAuthStore.getState().user?.profile_completed).toBe(true)
    })

    it('shows a lost race on the field and keeps the other values', async () => {
        vi.mocked(profileApi.setupProfile).mockRejectedValue(
            new ApiError(409, 'conflict', 'That handle is taken. Try another.'),
        )
        renderPage()

        typeInto(screen.getByLabelText('Handle'), 'contested')
        typeInto(screen.getByLabelText('Name'), 'Alice Smith')
        typeInto(screen.getByLabelText('Affiliation'), 'Institute of Papers')
        fireEvent.click(screen.getByRole('button', { name: /save card/i }))

        expect(await screen.findByText(/that handle is taken/i)).toBeInTheDocument()
        // Losing a filled-in form to a race is the worst outcome available.
        expect(screen.getByLabelText('Name')).toHaveValue('Alice Smith')
        expect(screen.getByLabelText('Affiliation')).toHaveValue('Institute of Papers')
        expect(screen.getByLabelText('Handle')).toHaveValue('contested')
    })

    it('does not vouch for a handle it has not checked yet', async () => {
        renderPage()

        typeInto(screen.getByLabelText('Handle'), 'alice')
        expect(await screen.findByText('Available')).toBeInTheDocument()

        // `availability` is keyed on the debounced value, so it still holds
        // alice's answer for 400ms after this keystroke. It must not be
        // presented as an answer about alicexyz.
        typeInto(screen.getByLabelText('Handle'), 'alicexyz')
        expect(screen.queryByText('Available')).not.toBeInTheDocument()
        expect(screen.getByText('Checking…')).toBeInTheDocument()
    })

    it('leaves for the library when the account turns out to be set up already', async () => {
        // The other 409. Without this the screen is a dead end: the message
        // lands under the handle field and every retry earns the same status.
        vi.mocked(profileApi.setupProfile).mockRejectedValue(
            new ApiError(409, 'conflict', 'Profile is already set up'),
        )
        const finished = baseUser({ username: 'alice', profile_completed: true })
        vi.mocked(profileApi.fetchCurrentUser).mockResolvedValue(finished)
        renderPage()

        typeInto(screen.getByLabelText('Handle'), 'alice')
        fireEvent.click(screen.getByRole('button', { name: /save card/i }))

        await waitFor(() => {
            expect(navigate).toHaveBeenCalledWith('/library', { replace: true })
        })
        expect(useAuthStore.getState().user?.profile_completed).toBe(true)
    })

    describe('subjects', () => {
        it('commits a chip on Enter', async () => {
                renderPage()
            addSubject('Retrieval')
            expect(screen.getByText('Retrieval')).toBeInTheDocument()
        })

        it('caps at five', async () => {
                renderPage()
            for (const s of ['One', 'Two', 'Three', 'Four', 'Five']) {
                addSubject(s)
            }
            // The input disappears once the cap is reached.
            expect(screen.queryByLabelText('Subjects')).not.toBeInTheDocument()
            expect(screen.getByText('Five')).toBeInTheDocument()
        })

        it('ignores a case-insensitive duplicate', async () => {
                renderPage()
            addSubject('NLP')
            addSubject('nlp')
            expect(screen.getAllByText(/^nlp$/i)).toHaveLength(1)
        })

        it('removes the last chip on backspace in an empty input', async () => {
                renderPage()
            addSubject('Retrieval')
            fireEvent.keyDown(screen.getByLabelText('Subjects'), { key: 'Backspace' })
            expect(screen.queryByText('Retrieval')).not.toBeInTheDocument()
        })
    })
})
