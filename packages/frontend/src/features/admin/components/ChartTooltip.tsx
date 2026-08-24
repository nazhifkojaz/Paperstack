import { useLayoutEffect, useRef } from 'react';
import { format } from 'date-fns';

export interface ChartTooltipRow {
    /** Series colour (any CSS colour); rows without one render plain. */
    color?: string;
    label: string;
    /** null means "not reported" — an em dash, never 0. */
    value: number | null;
    /** Verbatim rendering, e.g. a percentage — overrides formatValue. */
    display?: string;
}

/**
 * Instant, pointer-following tooltip for the charts. The native SVG
 * `<title>` it replaces is delayed ~1s by browsers and styled as an OS
 * tooltip; this one appears on the first pointermove and clamps itself
 * to the chart box so it never spills out of the figure. No portal —
 * the charts are small, self-contained figures.
 */
export function ChartTooltip({
    x,
    y,
    date,
    rows,
    footer,
    formatValue = String,
}: {
    /** Pointer position relative to the chart box. */
    x: number;
    y: number;
    /** ISO date of the active bucket. */
    date: string;
    rows: ChartTooltipRow[];
    /** Optional emphasised last row, e.g. a stacked total. */
    footer?: ChartTooltipRow;
    formatValue?: (value: number) => string;
}) {
    const ref = useRef<HTMLDivElement>(null);

    // Clamp against the chart box (the nearest positioned ancestor)
    // after layout, before paint.
    useLayoutEffect(() => {
        const el = ref.current;
        if (!el) return;
        const box = el.offsetParent as HTMLElement | null;
        let left = x + 14;
        let top = y + 14;
        if (box) {
            left = Math.min(left, Math.max(box.clientWidth - el.offsetWidth - 2, 0));
            top = Math.min(top, Math.max(box.clientHeight - el.offsetHeight - 2, 0));
        }
        el.style.left = `${left}px`;
        el.style.top = `${top}px`;
    });

    return (
        <div
            ref={ref}
            role="tooltip"
            className="pointer-events-none absolute left-0 top-0 z-10 min-w-36 border border-[hsl(var(--admin-rule))] bg-background px-2.5 py-2 text-xs shadow-sm"
        >
            <span className="admin-eyebrow block text-[hsl(var(--admin-quiet))]">
                {format(new Date(date), 'd MMM')}
            </span>
            <div className="mt-1.5 space-y-1">
                {rows.map((row) => (
                    <div key={row.label} className="flex items-center gap-2">
                        {row.color && (
                            <span
                                aria-hidden="true"
                                className="h-2 w-2 shrink-0 rounded-[2px]"
                                style={{ backgroundColor: row.color }}
                            />
                        )}
                        <span className="text-[hsl(var(--admin-ink-soft))]">{row.label}</span>
                        <span className="admin-mono ml-auto pl-3 font-medium text-foreground">
                            {row.display ?? (row.value == null ? '—' : formatValue(row.value))}
                        </span>
                    </div>
                ))}
            </div>
            {footer && (
                <div className="mt-1.5 flex items-center gap-2 border-t border-[hsl(var(--admin-rule))] pt-1.5">
                    <span className="font-medium text-foreground">{footer.label}</span>
                    <span className="admin-mono ml-auto pl-3 font-semibold text-foreground">
                        {footer.display ?? (footer.value == null ? '—' : formatValue(footer.value))}
                    </span>
                </div>
            )}
        </div>
    );
}
