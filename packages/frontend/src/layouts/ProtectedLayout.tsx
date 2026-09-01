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

    const { data, isLoading } = useQuery({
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

    // Prefer the freshly fetched user; fall back to the persisted one.
    const resolved = data ?? user
    const completed = resolved?.profile_completed === true
    const onWelcome = location.pathname === '/welcome'

    if (!completed && !onWelcome) return <Navigate to="/welcome" replace />
    if (completed && onWelcome) return <Navigate to="/library" replace />

    return <Outlet />
}
