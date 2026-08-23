import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Infinity as InfinityIcon } from 'lucide-react';
import { toast } from 'sonner';
import { fetchTierQuotas, updateTierQuotas, type QuotaFeature, type TierQuota } from '@/api/admin';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
    Chip,
    ErrorNote,
    Grid,
    GridHead,
    LoadingRows,
    Mono,
    PageHead,
    Td,
    Th,
    Tr,
} from './components/AdminPrimitives';
import { cn } from '@/lib/utils';

const FEATURES: { key: QuotaFeature; label: string; detail: string }[] = [
    { key: 'chat', label: 'Chat', detail: 'Messages in a paper or collection conversation' },
    { key: 'explain_paraphrase', label: 'Explain', detail: 'Explain or paraphrase a selection' },
    { key: 'auto_highlight_quick', label: 'Highlight — quick', detail: 'Single-pass highlighting' },
    {
        key: 'auto_highlight_thorough',
        label: 'Highlight — thorough',
        detail: 'Multi-batch pass over the whole paper',
    },
    { key: 'summary', label: 'Summaries', detail: 'Paper summaries and comparison matrices' },
];

const UNLIMITED = -1;

export function AdminTiersPage() {
    const queryClient = useQueryClient();
    const { data, isPending, isError, refetch } = useQuery({
        queryKey: ['admin', 'tiers'],
        queryFn: fetchTierQuotas,
    });

    /**
     * Only the values that have actually been edited, not a copy of the whole
     * table. Fields nobody touched keep tracking the server, so a refetch or a
     * change made elsewhere shows up instead of being masked by a stale draft.
     */
    const [edits, setEdits] = useState<Record<string, number>>({});

    const save = useMutation({
        mutationFn: (quotas: TierQuota[]) => updateTierQuotas(quotas),
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['admin'] });
            setEdits({});
            toast.success('Daily limits saved');
        },
        onError: (err: Error) => toast.error(err.message),
    });

    const saved = Object.fromEntries(
        (data ?? []).map((q) => [`${q.tier}/${q.feature}`, q.daily_limit]),
    );
    const valueFor = (key: string) => edits[key] ?? saved[key] ?? 0;
    const changed = Object.keys(edits).filter((k) => edits[k] !== saved[k]);

    function set(tier: 'free' | 'paid', feature: QuotaFeature, value: number) {
        setEdits((e) => ({ ...e, [`${tier}/${feature}`]: value }));
    }

    function submit() {
        save.mutate(
            changed.map((key) => {
                const [tier, feature] = key.split('/') as ['free' | 'paid', QuotaFeature];
                return { tier, feature, daily_limit: edits[key] };
            }),
        );
    }

    return (
        <div className="space-y-6">
            <PageHead
                title="Tiers"
                lede="What each tier gets per day on the in-house key. Users who bring their own OpenRouter key are unlimited on every tier."
                actions={
                    <Button size="sm" disabled={changed.length === 0 || save.isPending} onClick={submit}>
                        {save.isPending
                            ? 'Saving…'
                            : changed.length
                              ? `Save ${changed.length} change${changed.length === 1 ? '' : 's'}`
                              : 'Save changes'}
                    </Button>
                }
            />

            {isError && <ErrorNote message="Couldn't load daily limits." onRetry={refetch} />}
            {isPending && <LoadingRows rows={5} />}

            {!isPending && !isError && (
                <>
                    {/* Capped so the two tier columns sit near their feature
                        names instead of drifting to the far edge of a wide screen. */}
                    <Grid className="max-w-4xl">
                        <table className="w-full border-collapse text-sm">
                            <GridHead>
                                <tr>
                                    <Th>Feature</Th>
                                    <Th className="w-56">Free</Th>
                                    <Th className="w-56">Paid</Th>
                                </tr>
                            </GridHead>
                            <tbody>
                                {FEATURES.map(({ key, label, detail }) => (
                                    <Tr key={key}>
                                        <Td>
                                            <span className="block font-medium text-foreground">
                                                {label}
                                            </span>
                                            <span className="mt-0.5 block text-xs text-[hsl(var(--admin-quiet))]">
                                                {detail}
                                            </span>
                                        </Td>
                                        {(['free', 'paid'] as const).map((tier) => (
                                            <Td key={tier}>
                                                <LimitField
                                                    id={`${tier}-${key}`}
                                                    feature={label}
                                                    tier={tier}
                                                    value={valueFor(`${tier}/${key}`)}
                                                    dirty={changed.includes(`${tier}/${key}`)}
                                                    onChange={(v) => set(tier, key, v)}
                                                />
                                            </Td>
                                        ))}
                                    </Tr>
                                ))}
                            </tbody>
                        </table>
                    </Grid>

                    <p className="max-w-2xl text-xs leading-relaxed text-[hsl(var(--admin-quiet))]">
                        New limits apply at each user’s next daily reset (00:00 UTC). Someone who
                        has already spent 40 of 50 today isn’t topped up by raising the cap — use
                        the reset action on{' '}
                        <span className="text-foreground">Users</span> to hand it to them now.
                    </p>
                </>
            )}
        </div>
    );
}

/**
 * A limit is either a number or unlimited. Unlimited is a distinct state
 * rather than a magic value typed into the box, because -1 in a field labelled
 * "per day" reads as a bug.
 */
function LimitField({
    id,
    feature,
    tier,
    value,
    dirty,
    onChange,
}: {
    id: string;
    feature: string;
    tier: 'free' | 'paid';
    value: number;
    dirty: boolean;
    onChange: (value: number) => void;
}) {
    const unlimited = value === UNLIMITED;

    return (
        <div className="flex items-center gap-2">
            <Input
                id={id}
                aria-label={`${feature} limit for ${tier} tier`}
                type="number"
                min={0}
                inputMode="numeric"
                disabled={unlimited}
                value={unlimited ? '' : value}
                placeholder={unlimited ? '∞' : undefined}
                onChange={(e) => onChange(Math.max(0, Number(e.target.value) || 0))}
                className={cn(
                    'admin-mono h-8 w-20 text-sm',
                    dirty && 'border-[hsl(var(--admin-signal))] ring-1 ring-[hsl(var(--admin-signal))]/30',
                )}
            />
            {/* Quiet when off, loud when on. Ten identical "Unlimited" chips
                across the grid read as clutter; the state that matters is the
                one that's switched on. */}
            {/* Named for what pressing it does, which also keeps it distinct
                from the number field's own label. */}
            <button
                type="button"
                aria-pressed={unlimited}
                aria-label={
                    unlimited
                        ? `Set a daily limit for ${tier} ${feature}`
                        : `Remove the daily limit for ${tier} ${feature}`
                }
                title="No daily limit"
                onClick={() => onChange(unlimited ? 50 : UNLIMITED)}
                className="rounded focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
            >
                {unlimited ? (
                    <Chip tone="signal">
                        <InfinityIcon className="h-3 w-3" aria-hidden="true" />
                        Unlimited
                    </Chip>
                ) : (
                    <span className="flex h-6 w-6 items-center justify-center rounded text-[hsl(var(--admin-quiet))] transition-colors hover:bg-[hsl(var(--admin-rule))]/50 hover:text-foreground">
                        <InfinityIcon className="h-3.5 w-3.5" aria-hidden="true" />
                    </span>
                )}
            </button>
            {dirty && <Mono className="text-[hsl(var(--admin-signal))]">•</Mono>}
        </div>
    );
}
