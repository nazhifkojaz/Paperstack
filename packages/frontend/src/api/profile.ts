import { apiFetch } from './client'
import type { User } from '@/types/user'

export interface UsernameAvailability {
    username: string
    available: boolean
    reason: string | null
}

export interface ProfileSetupBody {
    username: string
    display_name?: string | null
    affiliation?: string | null
    research_interests?: string[] | null
}

/** Post-setup edits. The handle is deliberately not editable here. */
export type ProfileUpdateBody = Omit<ProfileSetupBody, 'username'>

/**
 * Read the current user fresh from the server.
 *
 * Lives here rather than in an auth module because the signup gate is its only
 * caller — OAuthCallbackPage deliberately hand-rolls its own `/auth/me` fetch,
 * since it runs before the token is in the store and so cannot use `apiFetch`.
 */
export async function fetchCurrentUser(): Promise<User> {
    return apiFetch<User>('/auth/me')
}

/**
 * Advisory availability check for the signup typeahead.
 *
 * Never treat a `true` here as a guarantee: the server's unique index is the
 * only real arbiter, and `setupProfile` can still come back 409.
 */
export async function checkUsername(username: string): Promise<UsernameAvailability> {
    const q = encodeURIComponent(username)
    return apiFetch<UsernameAvailability>(`/profile/username-available?username=${q}`)
}

/** Complete signup. Runs once; a second call returns 409. */
export async function setupProfile(body: ProfileSetupBody): Promise<User> {
    return apiFetch<User>('/profile/setup', {
        method: 'POST',
        body: JSON.stringify(body),
    })
}

export async function updateProfile(body: ProfileUpdateBody): Promise<User> {
    return apiFetch<User>('/profile', {
        method: 'PATCH',
        body: JSON.stringify(body),
    })
}
