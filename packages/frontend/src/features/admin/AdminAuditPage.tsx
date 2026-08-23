import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { format } from 'date-fns';
import { fetchAuditEntries, type AuditEntry } from '@/api/admin';
import { Button } from '@/components/ui/button';
import {
    Chip,
    Empty,
    ErrorNote,
    LoadingRows,
    Mono,
    PageHead,
} from './components/AdminPrimitives';
import { cn } from '@/lib/utils';

const PAGE_SIZE = 25;

const ACTION_LABELS: Record<string, string> = {
    'model.create': 'Added model',
    'model.update': 'Changed model',
    'model.delete': 'Removed model',
    'model.reorder': 'Reordered models',
    'tier_quota.update': 'Changed daily limits',
    'user.update': 'Changed account',
    'user.reset_quota': 'Restored daily limits',
    'setting.update': 'Changed settings',
};

/** Field-level before → after, so a row says what actually moved. */
function Diff({ entry }: { entry: AuditEntry }) {
    const before = entry.before ?? {};
    const after = entry.after ?? {};
    const keys = [...new Set([...Object.keys(before), ...Object.keys(after)])].filter(
        (k) => JSON.stringify(before[k]) !== JSON.stringify(after[k]),
    );

    if (keys.length === 0) return null;

    const render = (v: unknown) =>
        v === undefined || v === null ? '—' : typeof v === 'string' ? v : JSON.stringify(v);

    return (
        <ul className="mt-2 space-y-1">
            {keys.slice(0, 6).map((key) => (
                <li key={key} className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                    <Mono className="text-[0.6875rem] text-[hsl(var(--admin-quiet))]">{key}</Mono>
                    <Mono className="text-[0.6875rem] text-[hsl(var(--admin-quiet))] line-through decoration-1">
                        {render(before[key])}
                    </Mono>
                    <span className="text-[0.6875rem] text-[hsl(var(--admin-quiet))]" aria-hidden="true">
                        →
                    </span>
                    <Mono className="text-[0.6875rem] font-medium text-foreground">
                        {render(after[key])}
                    </Mono>
                </li>
            ))}
            {keys.length > 6 && (
                <li className="text-[0.6875rem] text-[hsl(var(--admin-quiet))]">
                    and {keys.length - 6} more
                </li>
            )}
        </ul>
    );
}

export function AdminAuditPage() {
    const [offset, setOffset] = useState(0);
    const { data, isPending, isError, refetch } = useQuery({
        queryKey: ['admin', 'audit', { offset }],
        queryFn: () => fetchAuditEntries({ limit: PAGE_SIZE, offset }),
    });

    const entries = data?.entries ?? [];
    const total = data?.total ?? 0;

    return (
        <div className="space-y-6">
            <PageHead
                title="Audit"
                lede="Every change made from this console. Runtime config has no commit history — this is the record."
                count={total ? `${total} entr${total === 1 ? 'y' : 'ies'}` : undefined}
            />

            {isError && <ErrorNote message="Couldn't load the audit trail." onRetry={refetch} />}
            {isPending && <LoadingRows rows={6} />}

            {!isPending && !isError && entries.length === 0 && (
                <Empty>
                    Nothing recorded yet. Model, tier, account, and settings changes all land here.
                </Empty>
            )}

            {/* A real chronological sequence, so the ledger is set as one:
                a single rule down the left with each entry hung off it. */}
            {entries.length > 0 && (
                <ol className="relative border-l border-[hsl(var(--admin-rule))] pl-6">
                    {entries.map((entry) => (
                        <li key={entry.id} className="relative pb-6 last:pb-0">
                            <span
                                className={cn(
                                    'absolute -left-[1.6875rem] top-1.5 h-1.5 w-1.5 rounded-full ring-4 ring-[hsl(var(--admin-deck))]',
                                    entry.action.startsWith('model.delete')
                                        ? 'bg-destructive'
                                        : entry.action.startsWith('setting.')
                                          ? 'bg-[hsl(var(--admin-signal))]'
                                          : 'bg-[hsl(var(--admin-quiet))]',
                                )}
                                aria-hidden="true"
                            />
                            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                                <span className="text-sm font-medium text-foreground">
                                    {ACTION_LABELS[entry.action] ?? entry.action}
                                </span>
                                {entry.target_id && (
                                    <Mono className="text-[hsl(var(--admin-quiet))]">
                                        {entry.target_id}
                                    </Mono>
                                )}
                                <Chip tone="muted" className="ml-auto">
                                    {format(new Date(entry.created_at), 'd MMM yyyy · HH:mm')}
                                </Chip>
                            </div>
                            <p className="mt-0.5 text-xs text-[hsl(var(--admin-quiet))]">
                                {entry.actor_email ?? 'Deleted account'}
                            </p>
                            <Diff entry={entry} />
                        </li>
                    ))}
                </ol>
            )}

            {total > PAGE_SIZE && (
                <div className="flex items-center justify-between border-t border-[hsl(var(--admin-rule))] pt-4">
                    <Mono className="text-[hsl(var(--admin-quiet))]">
                        {offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of {total}
                    </Mono>
                    <div className="flex gap-2">
                        <Button
                            variant="outline"
                            size="sm"
                            disabled={offset === 0}
                            onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                        >
                            Newer
                        </Button>
                        <Button
                            variant="outline"
                            size="sm"
                            disabled={offset + PAGE_SIZE >= total}
                            onClick={() => setOffset(offset + PAGE_SIZE)}
                        >
                            Older
                        </Button>
                    </div>
                </div>
            )}
        </div>
    );
}
