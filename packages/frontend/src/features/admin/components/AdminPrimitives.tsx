import { Download } from 'lucide-react';
import { cn } from '@/lib/utils';
import { parseDays, type DashboardDays } from '@/api/admin';
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from '@/components/ui/select';
import { MiniBars, type BarDatum } from './MiniBars';
import { MiniStackedBars, type StackedSeries } from './MiniStackedBars';
import { downloadCsv, type CsvRecord } from '../csv';
import { num } from '../format';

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

// A user's own key, by the provider that billed it.
const OWN_KEY_NAMES: Record<string, string> = {
    // Only in calls from before we stopped using OpenRouter.
    openrouter: 'OpenRouter key',
    'opencode-go': 'OpenCode Go key',
    'opencode-zen': 'OpenCode Zen key',
};

/**
 * Who paid for a call. Our key is the spend marker; a user's own key is
 * named by its provider, so BYOK usage stays traceable per source.
 */
export function KeyChip({ keyMode, provider }: { keyMode: string; provider?: string }) {
    if (keyMode === 'app') return <Chip tone="signal">app key</Chip>;
    return <Chip tone="muted">{(provider && OWN_KEY_NAMES[provider]) || 'BYOK'}</Chip>;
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
    onClick,
}: {
    children: React.ReactNode;
    className?: string;
    /** Marks a row that differs from the code default. */
    flagged?: boolean;
    /** Makes the whole row clickable and keyboard-activable (Enter). */
    onClick?: () => void;
}) {
    const interactive = Boolean(onClick);
    return (
        <tr
            onClick={onClick}
            tabIndex={interactive ? 0 : undefined}
            onKeyDown={
                interactive
                    ? (e) => {
                          if (e.key === 'Enter') onClick?.();
                      }
                    : undefined
            }
            className={cn(
                'border-b border-[hsl(var(--admin-rule))]/70 last:border-0',
                flagged && 'bg-[hsl(var(--admin-signal))]/[0.06]',
                interactive &&
                    'cursor-pointer hover:bg-[hsl(var(--admin-deck))] focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-[hsl(var(--admin-quiet))]',
                className,
            )}
        >
            {children}
        </tr>
    );
}

/** One KPI tile in the stat strips. `sub` is quiet context, never data. */
export function Stat({
    label,
    value,
    sub,
    tone = 'default',
}: {
    label: string;
    value: string;
    sub?: string;
    tone?: 'default' | 'danger';
}) {
    return (
        <div className="bg-background px-4 py-3.5">
            <Eyebrow>{label}</Eyebrow>
            <Mono
                className={cn(
                    'mt-2 block text-xl font-semibold tracking-tight',
                    tone === 'danger' ? 'text-destructive' : 'text-foreground',
                )}
            >
                {value}
            </Mono>
            {sub && (
                <span className="mt-1 block text-xs text-[hsl(var(--admin-quiet))]">{sub}</span>
            )}
        </div>
    );
}

export function Section({
    title,
    lede,
    children,
}: {
    title: string;
    lede: string;
    children: React.ReactNode;
}) {
    return (
        <section className="space-y-3">
            <div>
                <h2 className="text-sm font-semibold text-foreground">{title}</h2>
                <p className="mt-0.5 text-xs text-[hsl(var(--admin-quiet))]">{lede}</p>
            </div>
            {children}
        </section>
    );
}

/** The 7/30/90-day window selector shared by the dashboard and detail pages. */
export function WindowSelect({
    value,
    onChange,
}: {
    value: DashboardDays;
    onChange: (days: DashboardDays) => void;
}) {
    return (
        <Select value={String(value)} onValueChange={(v) => onChange(parseDays(v))}>
            <SelectTrigger className="h-8 w-36 text-xs" aria-label="Dashboard window">
                <SelectValue />
            </SelectTrigger>
            <SelectContent>
                <SelectItem value="7">Last 7 days</SelectItem>
                <SelectItem value="30">Last 30 days</SelectItem>
                <SelectItem value="90">Last 90 days</SelectItem>
            </SelectContent>
        </Select>
    );
}

/** Card wrapper for a mini chart: a title eyebrow plus MiniBars or, with
 *  `series`, the stacked variant with its legend. `errorData` passes
 *  through to MiniBars as the destructive-red error overlay. */
export function ChartCard({
    title,
    label,
    data,
    series,
    color,
    errorData,
    errorLabel,
}: {
    title: string;
    label: string;
    /** Single-series chart data. */
    data?: BarDatum[];
    /** Stacked-series data; renders MiniStackedBars with a legend. */
    series?: StackedSeries[];
    /** CSS custom-property name for the single-series bar colour. */
    color?: string;
    /** Per-day error counts aligned to `data` (red caps on bars). */
    errorData?: BarDatum[];
    /** Tooltip label for the error series. */
    errorLabel?: string;
}) {
    return (
        <div className="border border-[hsl(var(--admin-rule))] bg-background px-4 py-3.5">
            <Eyebrow>{title}</Eyebrow>
            <div className="mt-3">
                {series ? (
                    <MiniStackedBars series={series} label={label} formatValue={(v) => num(v)} />
                ) : (
                    <MiniBars
                        data={data ?? []}
                        label={label}
                        formatValue={(v) => num(v)}
                        color={color}
                        errorData={errorData}
                        errorLabel={errorLabel}
                    />
                )}
            </div>
        </div>
    );
}

/** Small export button for a table — downloads the row set as CSV. */
export function ExportButton({
    filename,
    records,
}: {
    filename: string;
    records: CsvRecord[];
}) {
    return (
        <button
            type="button"
            onClick={() => downloadCsv(filename, records)}
            className="inline-flex items-center gap-1.5 rounded border border-[hsl(var(--admin-rule))] px-2 py-1 text-[0.6875rem] font-medium text-[hsl(var(--admin-ink-soft))] hover:bg-[hsl(var(--admin-deck))] focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-[hsl(var(--admin-quiet))]"
        >
            <Download className="h-3 w-3" aria-hidden="true" />
            CSV
        </button>
    );
}

/** Right-aligned CSV export above a table's grid. */
export function TableExport({
    filename,
    records,
}: {
    filename: string;
    records: CsvRecord[];
}) {
    return (
        <div className="mb-2 flex justify-end">
            <ExportButton filename={filename} records={records} />
        </div>
    );
}
