import { useAuthStore } from '@/stores/authStore'
import { API_URL, BASE_URL } from '@/lib/config'

class ApiError extends Error {
    constructor(
        public status: number,
        public code: string,
        message: string,
    ) {
        super(message)
        this.name = 'ApiError'
    }
}

/**
 * Collapse a FastAPI error body into one readable line.
 *
 * `detail` is a string for an HTTPException but a *list* of error objects for a
 * Pydantic validation failure, and `new Error(list)` stringifies to
 * "[object Object]" — which is what screens were putting in front of users,
 * stamped under whichever field happened to be blamed. Name the field the
 * server actually rejected instead.
 */
function normalizeDetail(detail: unknown): string {
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) {
        const first = detail[0] as { msg?: unknown; loc?: unknown } | undefined
        const msg = typeof first?.msg === 'string' ? first.msg : null
        if (!msg) return 'Request failed'
        // `loc` is ["body", "affiliation"] — the tail is the field, and "body"
        // is a wrapper the user has no idea about.
        const loc = Array.isArray(first?.loc) ? first.loc : []
        const field = [...loc]
            .reverse()
            .find((part): part is string => typeof part === 'string' && part !== 'body')
        return field ? `${field}: ${msg}` : msg
    }
    return 'Request failed'
}

async function parseErrorBody(res: Response): Promise<{ detail: string; code: string }> {
    try {
        const err = await res.json()
        return {
            detail: normalizeDetail(err.detail),
            code: err.code ?? 'unknown',
        }
    } catch {
        return { detail: 'Request failed', code: 'unknown' }
    }
}

async function handleUnauthorized(): Promise<boolean> {
    const { refreshToken, setAuth, user, logout } = useAuthStore.getState()
    if (!refreshToken) {
        logout()
        return false
    }

    try {
        const res = await fetch(`${API_URL}/auth/refresh`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ refresh_token: refreshToken }),
        })

        if (!res.ok) {
            logout()
            return false
        }

        const data = await res.json()
        if (user) {
            setAuth(user, data.access_token, data.refresh_token ?? refreshToken)
        }
        return true
    } catch {
        logout()
        return false
    }
}

async function withAuthRefresh<T>(
    fetchFn: () => Promise<Response>,
    retry = true,
): Promise<Response> {
    const res = await fetchFn()

    if (res.status === 401 && retry) {
        const refreshed = await handleUnauthorized()
        if (refreshed) {
            return withAuthRefresh<T>(fetchFn, false)
        } else {
            window.location.href = `${BASE_URL}/login`
            throw new ApiError(401, 'unauthorized', 'Session expired. Please log in again.')
        }
    }

    return res
}

export async function apiFetch<T>(
    path: string,
    options: RequestInit & { authRequired?: boolean } = {},
): Promise<T> {
    const { accessToken } = useAuthStore.getState()
    const { authRequired = true, ...fetchOptions } = options

    const isFormData = fetchOptions.body instanceof FormData
    const headers: Record<string, string> = {
        ...(isFormData ? {} : { 'Content-Type': 'application/json' }),
        ...(fetchOptions.headers as Record<string, string>),
    }

    if (authRequired && accessToken) {
        headers['Authorization'] = `Bearer ${accessToken}`
    }

    const res = await withAuthRefresh<T>(() =>
        fetch(`${API_URL}${path}`, { ...fetchOptions, headers })
    )

    if (!res.ok) {
        const { detail, code } = await parseErrorBody(res)
        throw new ApiError(res.status, code, detail)
    }

    if (res.status === 204) return undefined as T

    return res.json() as Promise<T>
}


export async function apiFetchBlob(
    path: string,
    options: RequestInit = {},
): Promise<Blob> {
    const { accessToken } = useAuthStore.getState()

    const headers: Record<string, string> = {
        ...(options.headers as Record<string, string>),
    }

    if (accessToken) {
        headers['Authorization'] = `Bearer ${accessToken}`
    }

    const res = await withAuthRefresh<Blob>(() =>
        fetch(`${API_URL}${path}`, { ...options, headers })
    )

    if (!res.ok) {
        const { detail, code } = await parseErrorBody(res)
        throw new ApiError(res.status, code, detail)
    }

    return res.blob()
}

export { ApiError }
