import { useEffect, useId, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import {
    MODEL_SETTINGS_QUERY_KEYS,
    connectApiKey,
    deleteApiKey,
    fetchApiKeys,
    recheckApiKey,
    type ApiKeyInfo,
    type KeyProvider,
} from '@/api/settings'
import { cn } from '@/lib/utils'

const PROVIDERS: {
    id: KeyProvider
    name: string
    pitch: string
    help: React.ReactNode
}[] = [
    {
        id: 'openrouter',
        name: 'OpenRouter',
        pitch: 'Hundreds of models, billed to your OpenRouter account.',
        help: (
            <>
                Create one at{' '}
                <a
                    href="https://openrouter.ai/settings/keys"
                    target="_blank"
                    rel="noopener noreferrer"
                    className="underline underline-offset-2 hover:text-foreground"
                >
                    openrouter.ai/settings/keys
                </a>
                .
            </>
        ),
    },
    {
        id: 'opencode',
        name: 'OpenCode',
        pitch: 'One key for the Go plan, Zen balance, or both.',
        help: (
            <>
                Copy it from the OpenCode console. We check which plans it reaches. Go is meant
                for coding agents, and OpenCode watches its traffic for abuse.
            </>
        ),
    },
]

/** Live account state only arrives from a check, so it's kept for the session. */
type LastCheck = Pick<ApiKeyInfo, 'is_free_tier' | 'limit_remaining'>

function opencodePlans(plans: string[] | null): string {
    const go = plans?.includes('go') ?? false
    const zen = plans?.includes('zen') ?? false
    if (go && zen) return 'Go plan and Zen balance'
    if (go) return 'Go plan. Zen isn’t enabled on this key.'
    if (zen) return 'Zen balance. No Go plan on this key.'
    return 'Plans not checked yet'
}

function openrouterState(check: LastCheck | undefined): string | null {
    if (!check) return null
    if (check.limit_remaining != null) return `$${check.limit_remaining.toFixed(2)} left`
    return check.is_free_tier ? 'Free tier' : 'No spending limit set'
}

/**
 * Your own keys: one row per provider, with an inline connect flow.
 *
 * A key is checked with its provider before it's stored, so a bad paste is
 * caught here, in a sentence, rather than in the middle of a chat. Rows, not
 * cards: this mirrors the storage list above it in Settings.
 *
 * `expanded` lets the model picker's "connect" invitations open a row's form
 * from outside; the row scrolls itself into view when that happens.
 */
export function KeyConnections({
    expanded,
    onExpandedChange,
}: {
    expanded?: KeyProvider | null
    onExpandedChange?: (provider: KeyProvider | null) => void
}) {
    const queryClient = useQueryClient()
    const keys = useQuery({ queryKey: ['api-keys'], queryFn: fetchApiKeys })
    const [ownExpanded, setOwnExpanded] = useState<KeyProvider | null>(null)
    const [lastCheck, setLastCheck] = useState<Partial<Record<KeyProvider, LastCheck>>>({})
    const open = expanded !== undefined ? expanded : ownExpanded
    const setOpen = (provider: KeyProvider | null) => {
        setOwnExpanded(provider)
        onExpandedChange?.(provider)
    }

    function refreshAll() {
        for (const key of MODEL_SETTINGS_QUERY_KEYS) {
            queryClient.invalidateQueries({ queryKey: key })
        }
    }

    function remember(info: ApiKeyInfo) {
        setLastCheck((prev) => ({
            ...prev,
            [info.provider]: {
                is_free_tier: info.is_free_tier,
                limit_remaining: info.limit_remaining,
            },
        }))
    }

    const recheck = useMutation({
        mutationFn: (provider: KeyProvider) => recheckApiKey(provider),
        onSuccess: (info) => {
            remember(info)
            refreshAll()
            toast.success(`${nameOf(info.provider)} key checked`)
        },
        onError: (err: Error) => toast.error(err.message),
    })
    const remove = useMutation({
        mutationFn: (provider: KeyProvider) => deleteApiKey(provider),
        onSuccess: (_void, provider) => {
            refreshAll()
            toast.success(`${nameOf(provider)} key removed`)
        },
        onError: (err: Error) => toast.error(err.message),
    })

    return (
        <ul className="divide-y divide-border rounded-lg border border-border">
            {PROVIDERS.map((p) => (
                <KeyRow
                    key={p.id}
                    provider={p}
                    info={keys.data?.find((k) => k.provider === p.id)}
                    loading={keys.isPending}
                    lastCheck={lastCheck[p.id]}
                    open={open === p.id}
                    onOpen={() => setOpen(p.id)}
                    onClose={() => setOpen(null)}
                    onConnected={(info) => {
                        remember(info)
                        refreshAll()
                        setOpen(null)
                        toast.success(`${p.name} key connected`)
                    }}
                    onRecheck={() => recheck.mutate(p.id)}
                    rechecking={recheck.isPending && recheck.variables === p.id}
                    onRemove={() => remove.mutate(p.id)}
                    removing={remove.isPending && remove.variables === p.id}
                />
            ))}
        </ul>
    )
}

function nameOf(provider: KeyProvider): string {
    return PROVIDERS.find((p) => p.id === provider)?.name ?? provider
}

function KeyRow({
    provider,
    info,
    loading,
    lastCheck,
    open,
    onOpen,
    onClose,
    onConnected,
    onRecheck,
    rechecking,
    onRemove,
    removing,
}: {
    provider: (typeof PROVIDERS)[number]
    info: ApiKeyInfo | undefined
    loading: boolean
    lastCheck: LastCheck | undefined
    open: boolean
    onOpen: () => void
    onClose: () => void
    onConnected: (info: ApiKeyInfo) => void
    onRecheck: () => void
    rechecking: boolean
    onRemove: () => void
    removing: boolean
}) {
    const rowRef = useRef<HTMLLIElement>(null)
    const inputId = useId()
    const [key, setKey] = useState('')
    const [confirmRemove, setConfirmRemove] = useState(false)
    const connect = useMutation({
        mutationFn: () => connectApiKey(provider.id, key.trim()),
        onSuccess: (data) => {
            setKey('')
            onConnected(data)
        },
    })

    // Opened from elsewhere (a picker's invitation): bring the form into view.
    useEffect(() => {
        if (open) rowRef.current?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
    }, [open])

    const status =
        info &&
        (provider.id === 'opencode' ? opencodePlans(info.plans) : openrouterState(lastCheck))

    return (
        <li ref={rowRef} className="space-y-2 p-3" aria-label={`${provider.name} key`}>
            <div className="flex items-start justify-between gap-3">
                <div className="min-w-0 space-y-0.5">
                    <p className="text-sm font-medium">{provider.name}</p>
                    {info ? (
                        <p className="text-xs text-muted-foreground">
                            <span className="admin-mono">{info.key_preview}</span>
                            {status && <span>. {status}</span>}
                        </p>
                    ) : (
                        <p className="text-xs text-muted-foreground">{provider.pitch}</p>
                    )}
                </div>
                {info ? (
                    <span className="flex shrink-0 items-center gap-1.5 text-xs font-medium text-emerald-700 dark:text-emerald-400">
                        <span className="h-1.5 w-1.5 rounded-full bg-current" aria-hidden="true" />
                        Connected
                    </span>
                ) : (
                    !open &&
                    !loading && (
                        <Button variant="outline" size="sm" className="h-8 shrink-0" onClick={onOpen}>
                            Connect
                        </Button>
                    )
                )}
            </div>

            {info && !confirmRemove && (
                <div className="flex gap-1">
                    <Button
                        variant="ghost"
                        size="sm"
                        className="h-8 px-2 text-xs"
                        disabled={rechecking}
                        onClick={onRecheck}
                    >
                        {rechecking ? 'Checking…' : 'Check again'}
                    </Button>
                    <Button
                        variant="ghost"
                        size="sm"
                        className="h-8 px-2 text-xs text-destructive hover:text-destructive"
                        onClick={() => setConfirmRemove(true)}
                    >
                        Remove
                    </Button>
                </div>
            )}

            {info && confirmRemove && (
                <div className="flex flex-wrap items-center gap-2 rounded border border-border bg-muted/40 px-2.5 py-2">
                    <p className="flex-1 text-xs">
                        Remove this key? Anything you picked on it goes back to Paperstack.
                    </p>
                    <Button
                        variant="destructive"
                        size="sm"
                        className="h-8 text-xs"
                        disabled={removing}
                        onClick={() => {
                            onRemove()
                            setConfirmRemove(false)
                        }}
                    >
                        Remove key
                    </Button>
                    <Button
                        variant="ghost"
                        size="sm"
                        className="h-8 text-xs"
                        onClick={() => setConfirmRemove(false)}
                    >
                        Keep it
                    </Button>
                </div>
            )}

            {!info && open && (
                <form
                    className="space-y-1.5"
                    onSubmit={(e) => {
                        e.preventDefault()
                        if (key.trim() && !connect.isPending) connect.mutate()
                    }}
                >
                    <label htmlFor={inputId} className="sr-only">
                        {provider.name} key
                    </label>
                    <div className="flex gap-2">
                        <Input
                            id={inputId}
                            type="password"
                            autoComplete="off"
                            spellCheck={false}
                            autoFocus
                            placeholder={`Paste your ${provider.name} key`}
                            value={key}
                            onChange={(e) => {
                                setKey(e.target.value)
                                if (connect.isError) connect.reset()
                            }}
                            aria-invalid={connect.isError ? true : undefined}
                            className="h-9"
                        />
                        <Button
                            type="submit"
                            size="sm"
                            className="h-9 shrink-0"
                            disabled={!key.trim() || connect.isPending}
                        >
                            {connect.isPending ? 'Checking…' : 'Check and save'}
                        </Button>
                    </div>
                    {connect.isError ? (
                        <p role="alert" className="text-xs text-destructive">
                            {connect.error.message}
                        </p>
                    ) : (
                        <p className="text-xs text-muted-foreground">{provider.help}</p>
                    )}
                    <button
                        type="button"
                        onClick={() => {
                            setKey('')
                            connect.reset()
                            onClose()
                        }}
                        className={cn(
                            'text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground',
                        )}
                    >
                        Cancel
                    </button>
                </form>
            )}
        </li>
    )
}
