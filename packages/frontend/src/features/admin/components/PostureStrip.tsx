import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, Check } from 'lucide-react';
import { fetchAdminModels, fetchAdminSettings } from '@/api/admin';
import { listing, toGroup, useUpstreamModels } from '../upstreamModels';
import { Mono } from './AdminPrimitives';
import { cn } from '@/lib/utils';

/**
 * What production is doing that the code doesn't say.
 *
 * Most admin panels open with vanity totals — "15 models, 3 users". Those are
 * already visible in the tables below them. The operational question on a
 * surface with no deploy step, no PR, and no staging is the opposite one:
 * where has the running system drifted from its defaults, and is any of that
 * drift costing money right now?
 *
 * The global-fallback reading is the last rung of every Paperstack model that
 * has no fallback of its own. If OpenCode stops serving it, those models have
 * nothing working to fall back on, and nothing else on the page would say so.
 */

interface Reading {
    label: string;
    detail: string;
    flagged: boolean;
}

function useReadings(): { readings: Reading[]; ready: boolean } {
    const models = useQuery({ queryKey: ['admin', 'models'], queryFn: fetchAdminModels });
    const settings = useQuery({ queryKey: ['admin', 'settings'], queryFn: fetchAdminSettings });
    const opencode = useUpstreamModels('opencode');

    if (!models.data || !settings.data) return { readings: [], ready: false };

    const overridden = settings.data.filter((s) => s.is_overridden);
    const disabled = models.data.filter((m) => !m.enabled);

    const globalFallback = opencode.data?.global_fallback ?? null;
    const fallbackState = globalFallback
        ? listing(toGroup('opencode', opencode), globalFallback)
        : 'unknown';
    // Only what OpenCode's own list says counts against it: a list that
    // didn't load is no evidence either way.
    const fallbackBroken = fallbackState === 'unlisted' || fallbackState === 'unsupported';

    return {
        ready: true,
        readings: [
            {
                label: 'Settings overridden',
                detail: overridden.length
                    ? overridden.map((s) => s.key).join(', ')
                    : 'All at their code defaults',
                flagged: overridden.length > 0,
            },
            {
                label: 'Models disabled',
                detail: disabled.length
                    ? disabled.map((m) => m.model_id).join(', ')
                    : 'Whole catalog is selectable',
                flagged: disabled.length > 0,
            },
            {
                label: 'Global fallback',
                detail: !globalFallback
                    ? opencode.isPending
                        ? 'Checking OpenCode’s list…'
                        : 'None set: models without their own fall back nowhere'
                    : fallbackBroken
                      ? `${globalFallback}: not served by OpenCode any more`
                      : `${globalFallback}: served by OpenCode`,
                flagged: fallbackBroken || (!globalFallback && !opencode.isPending),
            },
        ],
    };
}

export function PostureStrip() {
    const { readings, ready } = useReadings();

    if (!ready) {
        return (
            <div className="h-[4.5rem] animate-pulse border-b border-[hsl(var(--admin-rule))] bg-[hsl(var(--admin-deck))]" />
        );
    }

    const drifting = readings.filter((r) => r.flagged);

    return (
        <div className="border-b border-[hsl(var(--admin-rule))] bg-[hsl(var(--admin-deck))]">
            <div className="mx-auto flex max-w-[1400px] flex-wrap items-stretch gap-x-10 gap-y-4 px-6 py-4 lg:px-10">
                <div className="flex min-w-[13rem] flex-col justify-center">
                    <div className="flex items-center gap-2">
                        <span
                            className={cn(
                                'admin-live-dot h-1.5 w-1.5 rounded-full',
                                drifting.length
                                    ? 'bg-[hsl(var(--admin-signal))]'
                                    : 'bg-emerald-500',
                            )}
                        />
                        <span className="admin-eyebrow text-foreground">Live in production</span>
                    </div>
                    <p className="mt-1.5 text-sm text-[hsl(var(--admin-quiet))]">
                        {drifting.length === 0
                            ? 'Running exactly as configured in code.'
                            : `${drifting.length} ${drifting.length === 1 ? 'reading differs' : 'readings differ'} from code defaults.`}
                    </p>
                </div>

                <ul className="flex flex-1 flex-wrap gap-x-8 gap-y-3">
                    {readings.map((r) => (
                        <li key={r.label} className="min-w-[14rem] max-w-sm flex-1">
                            <div className="flex items-center gap-1.5">
                                {r.flagged ? (
                                    <AlertTriangle
                                        className="h-3 w-3 shrink-0 text-[hsl(var(--admin-signal))]"
                                        aria-hidden="true"
                                    />
                                ) : (
                                    <Check
                                        className="h-3 w-3 shrink-0 text-emerald-600 dark:text-emerald-500"
                                        aria-hidden="true"
                                    />
                                )}
                                <span className="admin-eyebrow text-foreground">{r.label}</span>
                            </div>
                            <Mono
                                className={cn(
                                    'mt-1.5 block break-words leading-relaxed',
                                    r.flagged
                                        ? 'text-[hsl(38_92%_28%)] dark:text-[hsl(var(--admin-signal))]'
                                        : 'text-[hsl(var(--admin-quiet))]',
                                )}
                            >
                                {r.detail}
                            </Mono>
                        </li>
                    ))}
                </ul>
            </div>
        </div>
    );
}
