export type UserRole = 'user' | 'admin'
export type UserTier = 'free' | 'paid'

export interface User {
    id: string
    email?: string
    display_name?: string
    avatar_url?: string
    storage_provider: 'github' | 'google'
    /**
     * Advisory only — used to hide admin nav and render tier-aware UI. Every
     * real check is server-side; never treat these as a security boundary.
     */
    role: UserRole
    tier: UserTier
}
