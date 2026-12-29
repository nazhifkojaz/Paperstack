export type UserRole = 'user' | 'admin'
export type UserTier = 'free' | 'paid'

export interface User {
    id: string
    email?: string
    /** The Paperstack handle, chosen at signup. Provider-independent identity. */
    username?: string | null
    display_name?: string
    avatar_url?: string
    affiliation?: string | null
    research_interests?: string[] | null
    storage_provider: 'github' | 'google'
    /** New PDFs go to Paperstack's own storage, whatever `storage_provider` says. */
    files_hosted?: boolean
    /**
     * Whether signup was completed. Drives the /welcome gate.
     *
     * Optional on purpose: a store persisted before this feature shipped has
     * no such key, and `undefined` must be read as "unknown, go ask the
     * server" rather than as `false`. Treating it as false would pin a user
     * who has finished setup to the signup screen permanently.
     */
    profile_completed?: boolean
    /**
     * Advisory only — used to hide admin nav and render tier-aware UI. Every
     * real check is server-side; never treat these as a security boundary.
     */
    role: UserRole
    tier: UserTier
}
