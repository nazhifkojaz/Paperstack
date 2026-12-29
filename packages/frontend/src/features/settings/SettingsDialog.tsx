import { useState, useEffect } from 'react'
import {
    Dialog, DialogContent, DialogHeader, DialogTitle,
} from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Separator } from '@/components/ui/separator'
import { useAuthStore } from '@/stores/authStore'
import { useOnboardingStore } from '@/stores/onboardingStore'
import { updateStorageProvider, fetchConnectedAccounts, type KeyProvider } from '@/api/settings'
import { toast } from 'sonner'
import { SettingsOnboardingModal } from '@/features/onboarding/SettingsOnboardingModal'
import { ProfileSection } from './ProfileSection'
import { ModelChoices } from './ModelChoices'
import { KeyConnections } from './KeyConnections'

interface Props {
    open: boolean
    onOpenChange: (open: boolean) => void
}

const PROVIDERS = [
    {
        id: 'google' as const,
        label: 'Google Drive',
        description: 'PDFs stored in a Paperstack folder in your Google Drive.',
    },
    {
        id: 'github' as const,
        label: 'GitHub',
        description: 'PDFs stored in a private paperstack-library repository.',
    },
]

export function SettingsDialog({ open, onOpenChange }: Props) {
    const { user, setUser } = useAuthStore()
    const { hasSeenSettingsOnboarding } = useOnboardingStore()
    const [showOnboarding, setShowOnboarding] = useState(false)
    const [loading, setLoading] = useState(false)

    // Show onboarding modal on first settings open
    useEffect(() => {
        if (open && !hasSeenSettingsOnboarding) {
            setShowOnboarding(true)
        }
    }, [open, hasSeenSettingsOnboarding])

    // Storage state
    const [connectedProviders, setConnectedProviders] = useState<Set<string>>(new Set())

    // A picker's "connect a key" row opens that provider's form below.
    const [connecting, setConnecting] = useState<KeyProvider | null>(null)

    useEffect(() => {
        if (!open) return

        fetchConnectedAccounts()
            .then((accounts) => setConnectedProviders(new Set(accounts.map((a) => a.provider))))
            .catch(() => toast.error('Failed to load connected accounts'))
    }, [open])

    const handleStorageSwitch = async (provider: 'github' | 'google') => {
        if (!user || provider === user.storage_provider) return
        setLoading(true)
        try {
            const updated = await updateStorageProvider(provider)
            setUser({ ...user, storage_provider: updated.storage_provider })
            toast.success(`Storage switched to ${provider === 'google' ? 'Google Drive' : 'GitHub'}`)
        } catch (err: unknown) {
            const msg = err instanceof Error ? err.message : 'Failed to switch storage'
            toast.error(msg)
        } finally {
            setLoading(false)
        }
    }

    return (
        <>
        <Dialog open={open} onOpenChange={onOpenChange}>
            <DialogContent className="sm:max-w-lg max-h-[85vh] overflow-y-auto">
                <DialogHeader>
                    <DialogTitle>Settings</DialogTitle>
                </DialogHeader>

                <ProfileSection />

                <Separator />

                {/* Storage section */}
                <div className="space-y-3">
                    <h3 className="text-sm font-medium">Storage</h3>
                    {user?.files_hosted ? (
                        <p className="text-xs text-muted-foreground">
                            Paperstack stores the PDFs you add. PDFs from before are still in
                            your GitHub repo or Google Drive, and open as usual.
                        </p>
                    ) : (
                        <>
                            <p className="text-xs text-muted-foreground">
                                Choose where new PDFs are stored. Existing PDFs are not moved.
                            </p>
                            <div className="flex flex-col gap-2">
                                {PROVIDERS.map((p) => {
                                    const isActive = user?.storage_provider === p.id
                                    const isConnected = connectedProviders.has(p.id)
                                    return (
                                        <div
                                            key={p.id}
                                            className={`flex items-center justify-between rounded-lg border p-3 ${
                                                isActive ? 'border-primary bg-primary/5' : 'border-border'
                                            }`}
                                        >
                                            <div className="space-y-0.5">
                                                <p className="text-sm font-medium">{p.label}</p>
                                                <p className="text-xs text-muted-foreground">{p.description}</p>
                                            </div>
                                            {isActive ? (
                                                <span className="text-xs font-medium text-primary">Active</span>
                                            ) : isConnected ? (
                                                <Button
                                                    variant="outline"
                                                    size="sm"
                                                    disabled={loading}
                                                    onClick={() => handleStorageSwitch(p.id)}
                                                >
                                                    Switch
                                                </Button>
                                            ) : (
                                                <span className="text-xs text-muted-foreground">
                                                    Not connected
                                                </span>
                                            )}
                                        </div>
                                    )
                                })}
                            </div>
                        </>
                    )}
                </div>

                <Separator />

                {/* AI models: one pick per kind of work, grouped by who pays */}
                <div className="space-y-3">
                    <div>
                        <div className="flex items-center gap-2">
                            <h3 className="text-sm font-medium">AI models</h3>
                            <span className="rounded bg-secondary px-1.5 py-0.5 text-[10px] font-medium leading-none text-secondary-foreground">
                                {user?.tier === 'paid' ? 'Paid tier' : 'Free tier'}
                            </span>
                        </div>
                        <p className="text-xs text-muted-foreground mt-1">
                            Paperstack models use your daily credits. Models on your own keys
                            don&apos;t: your provider bills you directly.
                        </p>
                    </div>
                    <ModelChoices onConnect={setConnecting} />
                </div>

                <Separator />

                {/* Your own keys */}
                <div className="space-y-3">
                    <div>
                        <h3 className="text-sm font-medium">Your keys</h3>
                        <p className="text-xs text-muted-foreground mt-1">
                            Connect a key to pick from that provider&apos;s own models. Keys are
                            checked when you save them and never shown again.
                        </p>
                    </div>
                    <KeyConnections expanded={connecting} onExpandedChange={setConnecting} />
                </div>
            </DialogContent>
        </Dialog>

        <SettingsOnboardingModal
            open={showOnboarding}
            onOpenChange={(open) => {
                setShowOnboarding(open)
            }}
        />
        </>
    )
}
