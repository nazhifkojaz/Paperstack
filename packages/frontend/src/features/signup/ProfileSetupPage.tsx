import '@/features/auth/authFonts'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useAuthStore } from '@/stores/authStore'
import { checkUsername, setupProfile } from '@/api/profile'
import { ApiError } from '@/api/client'

const MAX_INTERESTS = 5
const MAX_INTEREST_LENGTH = 40
const DEBOUNCE_MS = 400
const FILE_ANIMATION_MS = 600

/** Mirrors app/core/username.py. The server is authoritative; this only lets
 *  the field say something useful before a round-trip. */
const HANDLE_PATTERN = /^[a-z0-9](?:[a-z0-9_-]*[a-z0-9])?$/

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

    // Prefill matters for existing accounts: the migration assigned them a
    // handle, and accepting it should cost one click.
    const [handle, setHandle] = useState(user?.username ?? '')
    const [displayName, setDisplayName] = useState(user?.display_name ?? '')
    const [affiliation, setAffiliation] = useState(user?.affiliation ?? '')
    const [interests, setInterests] = useState<string[]>(user?.research_interests ?? [])
    const [interestDraft, setInterestDraft] = useState('')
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

    const { mutate: submit, isPending } = useMutation({
        mutationFn: setupProfile,
        onSuccess: (updated) => {
            // File the card into the stack, then route. The delay is the one
            // orchestrated moment on these screens.
            setFiling(true)
            setTimeout(() => {
                setUser(updated)
                navigate('/library', { replace: true })
            }, FILE_ANIMATION_MS)
        },
        onError: (err) => {
            // A lost race, or a handle taken between the check and the submit.
            // Every other field stays intact — losing a filled-in form to a
            // race is the worst outcome available here.
            setServerError(
                err instanceof ApiError ? err.message : 'Something went wrong. Try again.',
            )
            handleRef.current?.focus()
        },
    })

    const commitInterest = () => {
        const value = interestDraft.trim().slice(0, MAX_INTEREST_LENGTH)
        if (!value) return
        if (interests.some((i) => i.toLowerCase() === value.toLowerCase())) {
            setInterestDraft('')
            return
        }
        if (interests.length >= MAX_INTERESTS) return
        setInterests([...interests, value])
        setInterestDraft('')
    }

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

    let handleStatus: string | null = null
    let handleStatusTone = 'muted'
    if (serverError) {
        handleStatus = serverError
        handleStatusTone = 'stamp'
    } else if (localError && handle.length > 0) {
        handleStatus = localError
    } else if (isChecking) {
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
                        {interests.length > 0 && (
                            <ol className="flex flex-wrap gap-x-4 gap-y-1">
                                {interests.map((interest, i) => (
                                    <li
                                        key={interest}
                                        className="auth-callno text-xs flex items-center gap-1.5"
                                    >
                                        <span style={{ color: 'var(--ink-soft)' }}>
                                            {i + 1}.
                                        </span>
                                        {interest}
                                        <button
                                            type="button"
                                            aria-label={`Remove ${interest}`}
                                            onClick={() =>
                                                setInterests(
                                                    interests.filter((x) => x !== interest),
                                                )
                                            }
                                            style={{ color: 'var(--ink-soft)' }}
                                            className="hover:opacity-70"
                                        >
                                            ×
                                        </button>
                                    </li>
                                ))}
                            </ol>
                        )}
                        {interests.length < MAX_INTERESTS && (
                            <div className="auth-field auth-rule pb-1">
                                <input
                                    id="interests"
                                    value={interestDraft}
                                    placeholder="Add a subject"
                                    maxLength={MAX_INTEREST_LENGTH}
                                    onChange={(e) => setInterestDraft(e.target.value)}
                                    onKeyDown={(e) => {
                                        if (e.key === 'Enter' || e.key === ',') {
                                            e.preventDefault()
                                            commitInterest()
                                        } else if (
                                            e.key === 'Backspace' &&
                                            !interestDraft &&
                                            interests.length
                                        ) {
                                            setInterests(interests.slice(0, -1))
                                        }
                                    }}
                                    onBlur={commitInterest}
                                    className="auth-input auth-callno text-xs"
                                />
                            </div>
                        )}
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
