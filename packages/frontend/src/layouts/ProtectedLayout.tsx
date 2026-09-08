import { useEffect } from 'react'
import { Navigate, Outlet, useLocation } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { useAuthStore } from '@/stores/authStore'
import { fetchCurrentUser } from '@/api/profile'

function AuthSplash() {
    return (
        <div className="min-h-screen flex items-center justify-center bg-background">
            <div className="flex flex-col items-center gap-4">
                <div className="text-3xl animate-pulse">📄</div>
                <p className="text-muted-foreground text-sm">Loading your library…</p>
            </div>
        </div>
    )
}

/**
 * Shown when the profile flag is unknown and the server will not say.
 *
 * Neither redirect is defensible here. Sending the user to /welcome puts an
 * established account with a full library on a signup form, where submitting
 * only earns a 409; letting them through hands an unfinished account an app
 * whose every request the server will refuse. So: say what happened, and offer
 * the retry, which is the only thing that can actually resolve it.
 */
function AuthUnreachable({ onRetry }: { onRetry: () => void }) {
    return (
        <div className="min-h-screen flex items-center justify-center bg-background px-6">
            <div className="flex flex-col items-center gap-4 text-center">
                <div className="text-3xl">📄</div>
                <p className="text-muted-foreground text-sm max-w-xs">
                    We couldn&apos;t reach your account just now.
                </p>
                <button
                    type="button"
                    onClick={onRetry}
                    className="text-sm underline underline-offset-4 hover:opacity-80"
                >
                    Try again
                </button>
            </div>
        </div>
    )
}

export function ProtectedLayout() {
    const accessToken = useAuthStore((s) => s.accessToken)
    const user = useAuthStore((s) => s.user)
    const setUser = useAuthStore((s) => s.setUser)
    const location = useLocation()

    // A store persisted before signup shipped has no `profile_completed` key.
    // `undefined` means unknown, NOT false: reading it as false would pin a
    // user who has already finished setup to /welcome forever, and reading it
    // as truthy would let an unfinished one straight into the library. The
    // only correct move is to go ask the server.
    const needsRefresh = !!accessToken && user?.profile_completed === undefined

    const { data, isLoading, isError, refetch } = useQuery({
        queryKey: ['auth', 'me'],
        queryFn: fetchCurrentUser,
        enabled: needsRefresh,
        // One retry, so a transient blip does not dump an established user
        // onto the signup screen, without making them wait through a long
        // backoff chain when the server is genuinely unreachable.
        retry: 1,
        staleTime: Infinity,
    })

    useEffect(() => {
        if (data) setUser(data)
    }, [data, setUser])

    if (!accessToken) return <Navigate to="/login" replace />

    if (needsRefresh && isLoading) return <AuthSplash />
    if (needsRefresh && isError) {
        return <AuthUnreachable onRetry={() => void refetch()} />
    }

    // Once the store has an answer it *is* the answer, and the query's cache is
    // no longer consulted. Preferring `data` here is what trapped a user who
    // had just finished setup: the query is disabled by then, but its cached
    // /auth/me still reads `profile_completed: false` and outranked the store
    // that ProfileSetupPage had updated a moment earlier, so /library bounced
    // them straight back to /welcome and a second submit only earned a 409.
    const resolved = needsRefresh ? data : user
    const completed = resolved?.profile_completed === true
    const onWelcome = location.pathname === '/welcome'

    if (!completed && !onWelcome) return <Navigate to="/welcome" replace />
    if (completed && onWelcome) return <Navigate to="/library" replace />

    return <Outlet />
}
