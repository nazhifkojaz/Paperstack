import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ProfileSection } from './ProfileSection'
import { useAuthStore } from '@/stores/authStore'
import type { User } from '@/types/user'
import * as profileApi from '@/api/profile'

vi.mock('@/api/profile', () => ({ updateProfile: vi.fn() }))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

const baseUser = (overrides: Partial<User> = {}): User => ({
    id: 'u1',
    storage_provider: 'github',
    role: 'user',
    tier: 'free',
    username: 'alice',
    profile_completed: true,
    ...overrides,
})

function renderSection() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } },
    })
    return render(
        <QueryClientProvider client={queryClient}>
            <ProfileSection />
        </QueryClientProvider>,
    )
}

describe('ProfileSection', () => {
    beforeEach(() => {
        vi.clearAllMocks()
        useAuthStore.setState({ user: baseUser(), accessToken: 't', refreshToken: null })
    })

    it('shows the handle read-only with an explanation', () => {
        renderSection()
        expect(screen.getByText('@alice')).toBeInTheDocument()
        expect(screen.getByText(/can't be changed yet/i)).toBeInTheDocument()
        // Read-only means no input for it — the promise in the copy has to hold.
        expect(screen.queryByLabelText('Handle')).not.toBeInTheDocument()
    })

    it('prefills the editable fields', () => {
        useAuthStore.setState({
            user: baseUser({
                display_name: 'Alice Smith',
                affiliation: 'Institute of Papers',
                research_interests: ['NLP'],
            }),
        })
        renderSection()
        expect(screen.getByLabelText('Name')).toHaveValue('Alice Smith')
        expect(screen.getByLabelText('Affiliation')).toHaveValue('Institute of Papers')
        expect(screen.getByText('NLP')).toBeInTheDocument()
    })

    it('saves the edited fields', async () => {
        vi.mocked(profileApi.updateProfile).mockResolvedValue(
            baseUser({ display_name: 'New Name' }),
        )
        renderSection()

        fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'New Name' } })
        fireEvent.change(screen.getByLabelText('Affiliation'), {
            target: { value: 'New Lab' },
        })
        fireEvent.click(screen.getByRole('button', { name: /save profile/i }))

        await waitFor(() => expect(profileApi.updateProfile).toHaveBeenCalled())
        expect(vi.mocked(profileApi.updateProfile).mock.calls[0][0]).toEqual({
            display_name: 'New Name',
            affiliation: 'New Lab',
            research_interests: [],
        })
    })

    it('writes the saved user back to the store', async () => {
        vi.mocked(profileApi.updateProfile).mockResolvedValue(
            baseUser({ display_name: 'New Name' }),
        )
        renderSection()

        fireEvent.click(screen.getByRole('button', { name: /save profile/i }))

        await waitFor(() => {
            expect(useAuthStore.getState().user?.display_name).toBe('New Name')
        })
    })

    it('sends an empty string to clear a field rather than omitting it', async () => {
        useAuthStore.setState({ user: baseUser({ affiliation: 'Somewhere' }) })
        vi.mocked(profileApi.updateProfile).mockResolvedValue(baseUser())
        renderSection()

        fireEvent.change(screen.getByLabelText('Affiliation'), { target: { value: '' } })
        fireEvent.click(screen.getByRole('button', { name: /save profile/i }))

        await waitFor(() => expect(profileApi.updateProfile).toHaveBeenCalled())
        // Omitting it would mean "leave alone", which cannot blank a field.
        expect(vi.mocked(profileApi.updateProfile).mock.calls[0][0].affiliation).toBe('')
    })

    describe('subjects', () => {
        it('adds a chip on Enter', () => {
            renderSection()
            const field = screen.getByLabelText('Subjects')
            fireEvent.change(field, { target: { value: 'Retrieval' } })
            fireEvent.keyDown(field, { key: 'Enter' })
            expect(screen.getByText('Retrieval')).toBeInTheDocument()
        })

        it('caps at five', () => {
            renderSection()
            for (const s of ['One', 'Two', 'Three', 'Four', 'Five']) {
                const field = screen.getByLabelText('Subjects')
                fireEvent.change(field, { target: { value: s } })
                fireEvent.keyDown(field, { key: 'Enter' })
            }
            expect(screen.queryByLabelText('Subjects')).not.toBeInTheDocument()
        })

        it('removes a chip', () => {
            useAuthStore.setState({ user: baseUser({ research_interests: ['NLP'] }) })
            renderSection()
            fireEvent.click(screen.getByRole('button', { name: 'Remove NLP' }))
            expect(screen.queryByText('NLP')).not.toBeInTheDocument()
        })
    })
})
