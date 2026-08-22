import { ApiError } from '@/api/client';

/** Compact "just now / 5m ago / 3h ago / 2d ago" relative timestamp. */
export function relativeTime(iso: string | null | undefined): string {
    if (!iso) return '';
    const then = new Date(iso).getTime();
    const now = Date.now();
    const diff = Math.max(0, now - then);
    const mins = Math.floor(diff / 60_000);
    if (mins < 1) return 'just now';
    if (mins < 60) return `${mins}m ago`;
    const hrs = Math.floor(mins / 60);
    if (hrs < 24) return `${hrs}h ago`;
    const days = Math.floor(hrs / 24);
    return `${days}d ago`;
}

/** The backend returns 400 when a collection has fewer than two eligible papers. */
export function isFewerThanTwoError(error: unknown): boolean {
    return error instanceof ApiError && error.status === 400;
}

/**
 * Shared Tailwind classes for the amber "outdated / duplicate" badges, with
 * dark-mode variants so they stay legible on a dark background.
 */
export const STALE_BADGE_CLASS =
    'border-amber-500/40 text-amber-600 bg-amber-500/10 dark:text-amber-400';
