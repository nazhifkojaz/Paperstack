import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { toast } from 'sonner'
import { useAuthStore } from '@/stores/authStore'
import { updateProfile } from '@/api/profile'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

const MAX_INTERESTS = 5
const MAX_INTEREST_LENGTH = 40

export function ProfileSection() {
    const user = useAuthStore((s) => s.user)
    const setUser = useAuthStore((s) => s.setUser)

    const [displayName, setDisplayName] = useState(user?.display_name ?? '')
    const [affiliation, setAffiliation] = useState(user?.affiliation ?? '')
    const [interests, setInterests] = useState<string[]>(user?.research_interests ?? [])
    const [draft, setDraft] = useState('')

    const { mutate: save, isPending } = useMutation({
        mutationFn: updateProfile,
        onSuccess: (updated) => {
            setUser(updated)
            toast.success('Profile saved')
        },
        onError: () => toast.error('Could not save your profile. Try again.'),
    })

    const commitInterest = () => {
        const value = draft.trim().slice(0, MAX_INTEREST_LENGTH)
        if (!value) return
        if (interests.some((i) => i.toLowerCase() === value.toLowerCase())) {
            setDraft('')
            return
        }
        if (interests.length >= MAX_INTERESTS) return
        setInterests([...interests, value])
        setDraft('')
    }

    return (
        <div className="space-y-3">
            <h3 className="text-sm font-medium">Profile</h3>

            <div className="flex flex-col gap-1">
                <Label className="text-xs text-muted-foreground">Handle</Label>
                <div className="flex items-center gap-2">
                    <span className="text-sm font-mono">@{user?.username ?? '—'}</span>
                    <span className="text-xs text-muted-foreground">
                        Handles can&apos;t be changed yet.
                    </span>
                </div>
            </div>

            <div className="flex flex-col gap-1">
                <Label htmlFor="profile-name" className="text-xs text-muted-foreground">
                    Name
                </Label>
                <Input
                    id="profile-name"
                    value={displayName}
                    onChange={(e) => setDisplayName(e.target.value)}
                />
            </div>

            <div className="flex flex-col gap-1">
                <Label
                    htmlFor="profile-affiliation"
                    className="text-xs text-muted-foreground"
                >
                    Affiliation
                </Label>
                <Input
                    id="profile-affiliation"
                    value={affiliation}
                    placeholder="University, lab, or company"
                    onChange={(e) => setAffiliation(e.target.value)}
                />
            </div>

            <div className="flex flex-col gap-1">
                <Label
                    htmlFor="profile-interests"
                    className="text-xs text-muted-foreground"
                >
                    Subjects
                </Label>
                {interests.length > 0 && (
                    <ol className="flex flex-wrap gap-2 mb-1">
                        {interests.map((interest, i) => (
                            <li
                                key={interest}
                                className="inline-flex items-center gap-1 rounded border border-border px-2 py-0.5 text-xs"
                            >
                                <span className="text-muted-foreground">{i + 1}.</span>
                                {interest}
                                <button
                                    type="button"
                                    aria-label={`Remove ${interest}`}
                                    onClick={() =>
                                        setInterests(interests.filter((x) => x !== interest))
                                    }
                                    className="text-muted-foreground hover:text-foreground"
                                >
                                    ×
                                </button>
                            </li>
                        ))}
                    </ol>
                )}
                {interests.length < MAX_INTERESTS && (
                    <Input
                        id="profile-interests"
                        value={draft}
                        placeholder="Add a subject"
                        maxLength={MAX_INTEREST_LENGTH}
                        onChange={(e) => setDraft(e.target.value)}
                        onKeyDown={(e) => {
                            if (e.key === 'Enter' || e.key === ',') {
                                e.preventDefault()
                                commitInterest()
                            } else if (e.key === 'Backspace' && !draft && interests.length) {
                                setInterests(interests.slice(0, -1))
                            }
                        }}
                        onBlur={commitInterest}
                    />
                )}
            </div>

            <Button
                size="sm"
                disabled={isPending}
                onClick={() =>
                    save({
                        display_name: displayName.trim(),
                        affiliation: affiliation.trim(),
                        research_interests: interests,
                    })
                }
            >
                {isPending ? 'Saving…' : 'Save profile'}
            </Button>
        </div>
    )
}
