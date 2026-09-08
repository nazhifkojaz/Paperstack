import '@/features/auth/authFonts'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useAuthStore } from '@/stores/authStore'
import { checkUsername, fetchCurrentUser, setupProfile } from '@/api/profile'
import { ApiError } from '@/api/client'
import { SubjectsInput } from '@/components/SubjectsInput'

const MAX_NAME_LENGTH = 255
const MAX_AFFILIATION_LENGTH = 200
const DEBOUNCE_MS = 400
const FILE_ANIMATION_MS = 600

/** Mirrors app/core/username.py. The server is authoritative; this only lets
 *  the field say something useful before a round-trip. */
const HANDLE_PATTERN = /^[a-z0-9](?:[a-z0-9_-]*[a-z0-9])?$/

/** Mirrors generate_placeholder_username in app/core/username.py, and the
 *  fallback migration 7c1a4b9e2d05 hands a row it cannot derive a name from.
 *  Both mean the same thing: this handle was assigned, not chosen. Prefilling
 *  one would present a random string as though it were a suggestion. */
const ASSIGNED_HANDLE = /^user-[0-9a-f]{12}$/

function localHandleError(name: string): string | null {
    if (name.length < 3) return 'Handles are at least 3 characters.'
    if (name.length > 30) return 'Handles are at most 30 characters.'
    if (!HANDLE_PATTERN.test(name)) {
        return 'Use letters, numbers, hyphens, and underscores. Start and end with a letter or number.'
    }
    return null
}

export function ProfileSetupPage() {
    const navigate = useNavigate()
    const user = useAuthStore((s) => s.user)
    const setUser = useAuthStore((s) => s.setUser)

    // Prefill matters for existing accounts: the migration derived a handle
    // from their identity, and accepting it should cost one click. A
    // machine-assigned one is not a suggestion, so it starts empty instead.
    const [handle, setHandle] = useState(() => {
        const assigned = user?.username ?? ''
        return ASSIGNED_HANDLE.test(assigned) ? '' : assigned
    })
    const [displayName, setDisplayName] = useState(user?.display_name ?? '')
    const [affiliation, setAffiliation] = useState(user?.affiliation ?? '')
    const [interests, setInterests] = useState<string[]>(user?.research_interests ?? [])
    const [serverError, setServerError] = useState<string | null>(null)
    const [filing, setFiling] = useState(false)

    const [debounced, setDebounced] = useState(handle)
    useEffect(() => {
        const t = setTimeout(() => setDebounced(handle), DEBOUNCE_MS)
        return () => clearTimeout(t)
    }, [handle])

    const localError = useMemo(() => localHandleError(handle), [handle])

    const { data: availability, isFetching: isChecking } = useQuery({
        queryKey: ['username-available', debounced],
        queryFn: () => checkUsername(debounced),
        // Don't spend a request on something the client already knows is bad,
        // and don't check a stale value while the user is still typing.
        enabled:
            debounced.length > 0 && !localHandleError(debounced) && debounced === handle,
        retry: false,
        staleTime: 30_000,
    })

    const handleRef = useRef<HTMLInputElement>(null)

    // The filing animation outlives the render that started it, so the timer
    // has to be cancellable: if the user leaves within those 600ms it would
    // otherwise still fire setUser and navigate, overriding wherever they
    // actually went.
    const filingTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
    useEffect(
        () => () => {
            if (filingTimer.current) clearTimeout(filingTimer.current)
        },
        [],
    )

    const { mutate: submit, isPending } = useMutation({
        mutationFn: setupProfile,
        onSuccess: (updated) => {
            // File the card into the stack, then route. The delay is the one
            // orchestrated moment on these screens.
            setFiling(true)
            filingTimer.current = setTimeout(() => {
                setUser(updated)
                navigate('/library', { replace: true })
            }, FILE_ANIMATION_MS)
        },
        onError: async (err) => {
            if (err instanceof ApiError && err.status === 409) {
                // Two unrelated conflicts share this status: someone else just
                // took the handle, or this account finished setup elsewhere —
                // another tab, or a redirect that raced the store. Ask the
                // server which, rather than matching on the message text.
                // Without this the second case is a dead end: the form reports
                // "Profile is already set up" under the handle field and every
                // retry earns the same 409.
                const current = await fetchCurrentUser().catch(() => null)
                if (current?.profile_completed) {
                    setUser(current)
                    navigate('/library', { replace: true })
                    return
                }
            }
            // A lost race, or a handle taken between the check and the submit.
            // Every other field stays intact — losing a filled-in form to a
            // race is the worst outcome available here.
            setServerError(
                err instanceof ApiError ? err.message : 'Something went wrong. Try again.',
            )
            handleRef.current?.focus()
        },
    })

    const onSubmit = (e: React.FormEvent) => {
        e.preventDefault()
        setServerError(null)
        if (localError) return
        submit({
            username: handle,
            display_name: displayName.trim() || null,
            affiliation: affiliation.trim() || null,
            research_interests: interests,
        })
    }

    // The availability check is advisory, so it never gates submit — only a
    // rule the client can decide on its own does.
    const canSubmit = !localError && !isPending && !filing

    // `availability` is keyed on the debounced handle, so for the 400ms after
    // each keystroke it still holds the previous value's answer. Letting it
    // speak in that window means the line under the field reads "Available"
    // about a handle that has never been checked.
    const checkPending = debounced !== handle

    let handleStatus: string | null = null
    let handleStatusTone = 'muted'
    if (serverError) {
        handleStatus = serverError
        handleStatusTone = 'stamp'
    } else if (handle.length === 0) {
        handleStatus = null
    } else if (localError) {
        handleStatus = localError
    } else if (isChecking || checkPending) {
        handleStatus = 'Checking…'
    } else if (availability && !availability.available) {
        handleStatus = availability.reason
        handleStatusTone = 'stamp'
    } else if (availability?.available) {
        handleStatus = 'Available'
        handleStatusTone = 'stamp'
    }

    return (
        <div className="auth-surface min-h-screen flex items-center justify-center px-5 py-12">
            <div className="w-full max-w-md flex flex-col gap-6">
                <div className="flex flex-col gap-1.5">
                    <h1 className="text-2xl tracking-tight" style={{ fontWeight: 500 }}>
                        Your catalogue card
                    </h1>
                    <p
                        className="text-sm leading-relaxed"
                        style={{ color: 'rgba(242, 240, 233, 0.6)' }}
                    >
                        Only the handle is required. The rest you can change later in
                        Settings.
                    </p>
                </div>

                <form
                    onSubmit={onSubmit}
                    className={`auth-card p-6 flex flex-col gap-5 ${filing ? 'auth-filing' : ''}`}
                >
                    {/* Call number — the card's unique key. The status line lives
                        inside this group so it sits under the rule naturally,
                        rather than being pulled up against it. */}
                    <div className="flex flex-col gap-1">
                        <div className="auth-field auth-rule pb-2 flex flex-col gap-1">
                            <label htmlFor="handle" className="auth-label">
                                Handle
                            </label>
                            <div className="flex items-baseline gap-1">
                                <span className="auth-callno auth-stamp text-sm">@</span>
                                <input
                                    id="handle"
                                    ref={handleRef}
                                    value={handle}
                                    autoFocus
                                    autoComplete="off"
                                    spellCheck={false}
                                    // Normalise as they type, so the field always
                                    // shows exactly what will be stored.
                                    onChange={(e) => {
                                        setHandle(e.target.value.trim().toLowerCase())
                                        setServerError(null)
                                    }}
                                    aria-describedby="handle-status"
                                    aria-invalid={!!localError && handle.length > 0}
                                    className="auth-input auth-callno text-sm"
                                />
                            </div>
                        </div>
                        <p
                            id="handle-status"
                            aria-live="polite"
                            className="auth-label min-h-4"
                            style={
                                handleStatusTone === 'stamp'
                                    ? { color: 'var(--stamp)' }
                                    : undefined
                            }
                        >
                            {handleStatus}
                        </p>
                    </div>

                    {/* Author heading. */}
                    <div className="auth-field auth-rule pb-2 flex flex-col gap-1">
                        <label htmlFor="display-name" className="auth-label">
                            Name
                        </label>
                        <input
                            id="display-name"
                            value={displayName}
                            maxLength={MAX_NAME_LENGTH}
                            onChange={(e) => setDisplayName(e.target.value)}
                            className="auth-input text-base"
                            style={{ fontFamily: 'var(--font-display)' }}
                        />
                    </div>

                    {/* Imprint line. */}
                    <div className="auth-field auth-rule pb-2 flex flex-col gap-1">
                        <label htmlFor="affiliation" className="auth-label">
                            Affiliation
                        </label>
                        <input
                            id="affiliation"
                            value={affiliation}
                            placeholder="University, lab, or company"
                            // Matches app/schemas/profile.py. Without it the
                            // server answers 422 for a long lab address and the
                            // message lands under the handle, which was fine.
                            maxLength={MAX_AFFILIATION_LENGTH}
                            onChange={(e) => setAffiliation(e.target.value)}
                            className="auth-input text-sm"
                        />
                    </div>

                    {/* Subject tracings — numbered, because on a real catalogue
                        card this list genuinely is. */}
                    <div className="flex flex-col gap-2">
                        <label htmlFor="interests" className="auth-label">
                            Subjects
                        </label>
                        <SubjectsInput
                            variant="card"
                            inputId="interests"
                            value={interests}
                            onChange={setInterests}
                        />
                    </div>

                    <button
                        type="submit"
                        disabled={!canSubmit}
                        className="auth-label mt-1 self-end rounded-sm px-4 py-2 transition-opacity hover:opacity-85 disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-offset-2"
                        style={{
                            background: 'var(--stamp)',
                            color: 'var(--stock)',
                            outlineColor: 'var(--stamp)',
                        }}
                    >
                        {isPending || filing ? 'Filing…' : 'Save card'}
                    </button>
                </form>
            </div>
        </div>
    )
}
