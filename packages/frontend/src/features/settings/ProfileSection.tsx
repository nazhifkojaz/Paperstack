import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { toast } from 'sonner'
import { useAuthStore } from '@/stores/authStore'
import { updateProfile } from '@/api/profile'
import { ApiError } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { SubjectsInput } from '@/components/SubjectsInput'

const MAX_NAME_LENGTH = 255
const MAX_AFFILIATION_LENGTH = 200

export function ProfileSection() {
    const user = useAuthStore((s) => s.user)
    const setUser = useAuthStore((s) => s.setUser)

    const [displayName, setDisplayName] = useState(user?.display_name ?? '')
    const [affiliation, setAffiliation] = useState(user?.affiliation ?? '')
    const [interests, setInterests] = useState<string[]>(user?.research_interests ?? [])

    const { mutate: save, isPending } = useMutation({
        mutationFn: updateProfile,
        onSuccess: (updated) => {
            setUser(updated)
            toast.success('Profile saved')
        },
        // Show what the server actually objected to. A generic message here
        // left a rejected field impossible to identify — see normalizeDetail
        // in api/client.ts, which is what makes a 422 body readable.
        onError: (err) =>
            toast.error(
                err instanceof ApiError
                    ? err.message
                    : 'Could not save your profile. Try again.',
            ),
    })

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
                    maxLength={MAX_NAME_LENGTH}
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
                    maxLength={MAX_AFFILIATION_LENGTH}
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
                <SubjectsInput
                    variant="settings"
                    inputId="profile-interests"
                    value={interests}
                    onChange={setInterests}
                />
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
