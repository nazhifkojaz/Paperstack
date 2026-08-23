import { cn } from '@/lib/utils';

/**
 * Small, wide-tracked uppercase label — the console's structural voice.
 * Used for column heads and field labels, never for prose.
 */
export function Eyebrow({
    children,
    className,
}: {
    children: React.ReactNode;
    className?: string;
}) {
    return (
        <span
            className={cn('admin-eyebrow text-[hsl(var(--admin-quiet))]', className)}
        >
            {children}
        </span>
    );
}

/** Identifiers, counts, timestamps. Anything a person might compare character by character. */
export function Mono({
    children,
    className,
}: {
    children: React.ReactNode;
    className?: string;
}) {
    return <span className={cn('admin-mono text-[0.8125rem]', className)}>{children}</span>;
}

/**
 * A state marker. `signal` is the amber "differs from default / costs money"
 * state and is the only thing in the console allowed to use that colour.
 */
export function Chip({
    children,
    tone = 'neutral',
    className,
}: {
    children: React.ReactNode;
    tone?: 'neutral' | 'signal' | 'muted' | 'danger';
    className?: string;
}) {
    return (
        <span
            className={cn(
                'inline-flex items-center gap-1.5 rounded border px-1.5 py-0.5 text-[0.6875rem] font-medium leading-4 whitespace-nowrap',
                tone === 'neutral' &&
                    'border-[hsl(var(--admin-rule))] bg-background text-foreground',
                tone === 'muted' &&
                    'border-transparent bg-[hsl(var(--admin-rule))]/40 text-[hsl(var(--admin-quiet))]',
                tone === 'signal' &&
                    'border-[hsl(var(--admin-signal))]/45 bg-[hsl(var(--admin-signal))]/12 text-[hsl(38_92%_28%)] dark:text-[hsl(var(--admin-signal))]',
                tone === 'danger' &&
                    'border-destructive/40 bg-destructive/10 text-destructive',
                className,
            )}
        >
            {children}
        </span>
    );
}

/** Page header. `count` is the one number worth stating; anything else belongs in the table. */
export function PageHead({
    title,
    lede,
    count,
    actions,
}: {
    title: string;
    lede: string;
    count?: string;
    actions?: React.ReactNode;
}) {
    return (
        <div className="flex flex-wrap items-end justify-between gap-4 border-b border-[hsl(var(--admin-rule))] pb-5">
            <div className="min-w-0">
                <h1 className="text-[1.375rem] font-semibold tracking-tight text-foreground">
                    {title}
                </h1>
                <p className="mt-1 max-w-2xl text-sm text-[hsl(var(--admin-quiet))]">{lede}</p>
                {count && <Mono className="mt-2 block text-[hsl(var(--admin-quiet))]">{count}</Mono>}
            </div>
            {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
        </div>
    );
}

/** An empty state is an invitation to act, not an apology. */
export function Empty({ children }: { children: React.ReactNode }) {
    return (
        <div className="border border-dashed border-[hsl(var(--admin-rule))] px-6 py-14 text-center text-sm text-[hsl(var(--admin-quiet))]">
            {children}
        </div>
    );
}

export function LoadingRows({ rows = 4 }: { rows?: number }) {
    return (
        <div className="space-y-px" aria-busy="true" aria-live="polite">
            <span className="sr-only">Loading</span>
            {Array.from({ length: rows }).map((_, i) => (
                <div
                    key={i}
                    className="h-12 animate-pulse bg-[hsl(var(--admin-rule))]/30"
                    style={{ animationDelay: `${i * 90}ms` }}
                />
            ))}
        </div>
    );
}

export function ErrorNote({ message, onRetry }: { message: string; onRetry?: () => void }) {
    return (
        <div className="border border-destructive/40 bg-destructive/5 px-4 py-3 text-sm text-destructive">
            <p>{message}</p>
            {onRetry && (
                <button
                    type="button"
                    onClick={onRetry}
                    className="mt-2 underline underline-offset-4 hover:no-underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-destructive"
                >
                    Try again
                </button>
            )}
        </div>
    );
}

/** Shared table chrome: hairlines, mono data, no card shadow. */
export function Grid({ children, className }: { children: React.ReactNode; className?: string }) {
    return (
        <div
            className={cn(
                'overflow-x-auto border border-[hsl(var(--admin-rule))] bg-background',
                className,
            )}
        >
            {children}
        </div>
    );
}

export function GridHead({ children }: { children: React.ReactNode }) {
    return (
        <thead className="border-b border-[hsl(var(--admin-rule))] bg-[hsl(var(--admin-deck))]">
            {children}
        </thead>
    );
}

export function Th({
    children,
    className,
}: {
    children?: React.ReactNode;
    className?: string;
}) {
    return (
        <th className={cn('px-3 py-2.5 text-left align-middle', className)}>
            <Eyebrow>{children}</Eyebrow>
        </th>
    );
}

export function Td({
    children,
    className,
}: {
    children?: React.ReactNode;
    className?: string;
}) {
    return <td className={cn('px-3 py-2.5 align-middle', className)}>{children}</td>;
}

export function Tr({
    children,
    className,
    flagged,
}: {
    children: React.ReactNode;
    className?: string;
    /** Marks a row that differs from the code default. */
    flagged?: boolean;
}) {
    return (
        <tr
            className={cn(
                'border-b border-[hsl(var(--admin-rule))]/70 last:border-0',
                flagged && 'bg-[hsl(var(--admin-signal))]/[0.06]',
                className,
            )}
        >
            {children}
        </tr>
    );
}
