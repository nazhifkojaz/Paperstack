import { useRef } from 'react';
import { format } from 'date-fns';
import { ChartTooltip } from './ChartTooltip';
import { Gridlines, ScaleOverlay, TickRow, type BarDatum } from './MiniBars';
import { H, PAD_TOP, W, chartTicks, useChartPointer } from './chartShared';

export interface StackedSeries {
    /** Legend and tooltip label. */
    label: string;
    /** CSS custom-property name for the series colour. */
    color: string;
    /** null means "not reported" — the series contributes nothing that day. */
    data: BarDatum[];
}

/**
 * The stacked sibling of `MiniBars`: same geometry, same pointer and
 * keyboard behaviour, N series stacked bottom-up with a legend row
 * above the chart. The null rule carries over per series — an
 * unreported series adds no segment, and a day where *every* series is
 * null renders as a gap, never a zero bar.
 */
export function MiniStackedBars({
    series,
    label,
    formatValue = String,
}: {
    series: StackedSeries[];
    /** Accessible name, e.g. "Tokens per day". */
    label: string;
    formatValue?: (value: number) => string;
}) {
    const boxRef = useRef<HTMLDivElement>(null);
    const dates = series[0]?.data.map((d) => d.date) ?? [];
    const length = dates.length;
    const { active, pointer, pointerProps } = useChartPointer(length, boxRef);

    // Day totals: null only when every series is null (the gap rule).
    const totals = dates.map((_, i) => {
        const values = series.map((s) => s.data[i]?.value ?? null);
        if (values.every((v) => v == null)) return null;
        return values.reduce<number>((sum, v) => sum + (v ?? 0), 0);
    });
    const max = Math.max(0, ...totals.map((t) => t ?? 0));
    const slot = W / Math.max(length, 1);
    const barWidth = Math.max(slot * 0.62, 1);
    const total = totals.reduce<number>((sum, t) => sum + (t ?? 0), 0);
    const peakIdx = max > 0 ? totals.findIndex((t) => t === max) : -1;

    return (
        <figure
            className="relative m-0 cursor-crosshair focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[hsl(var(--admin-quiet))]"
            tabIndex={0}
            {...pointerProps}
        >
            <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1">
                {series.map((s) => (
                    <span
                        key={s.label}
                        className="flex items-center gap-1.5 text-xs text-[hsl(var(--admin-ink-soft))]"
                    >
                        <span
                            aria-hidden="true"
                            className="h-2 w-2 shrink-0 rounded-[2px]"
                            style={{ backgroundColor: `hsl(var(${s.color}))` }}
                        />
                        {s.label}
                    </span>
                ))}
            </div>
            <div ref={boxRef} className="relative">
                <svg
                    viewBox={`0 0 ${W} ${H}`}
                    preserveAspectRatio="none"
                    className="block h-24 w-full"
                    role="img"
                    aria-label={
                        peakIdx >= 0
                            ? `${label}: peak ${formatValue(max)} on ${format(new Date(dates[peakIdx]), 'd MMM')}, ${formatValue(total)} in the window`
                            : `${label}: nothing recorded in this window`
                    }
                >
                    {max > 0 && <Gridlines />}
                    {max > 0 &&
                        dates.flatMap((date, i) => {
                            const segments: { y: number; h: number; color: string }[] = [];
                            let y = H;
                            for (const s of series) {
                                const v = s.data[i]?.value;
                                if (v == null) continue;
                                const h = Math.max((v / max) * (H - PAD_TOP), 0.75);
                                y -= h;
                                segments.push({ y, h, color: s.color });
                            }
                            return segments.map((seg, j) => (
                                <rect
                                    key={`${date}-${j}`}
                                    x={i * slot + (slot - barWidth) / 2}
                                    y={seg.y}
                                    width={barWidth}
                                    height={seg.h}
                                    fill={`hsl(var(${seg.color}))`}
                                    fillOpacity={
                                        active == null ? 0.85 : active === i ? 1 : 0.45
                                    }
                                    className="transition-[fill-opacity] duration-100"
                                />
                            ));
                        })}
                    <line
                        x1={0}
                        x2={W}
                        y1={H - 0.5}
                        y2={H - 0.5}
                        vectorEffect="non-scaling-stroke"
                        className="stroke-[hsl(var(--admin-rule))]"
                    />
                </svg>
                {max > 0 ? (
                    <ScaleOverlay max={max} formatValue={formatValue} />
                ) : (
                    <span className="pointer-events-none absolute inset-x-0 top-0 flex h-24 items-center justify-center text-xs text-[hsl(var(--admin-quiet))]">
                        Nothing recorded in this window
                    </span>
                )}
                {active != null && pointer && (
                    <ChartTooltip
                        x={pointer.x}
                        y={pointer.y}
                        date={dates[active]}
                        rows={series.map((s) => ({
                            label: s.label,
                            color: `hsl(var(${s.color}))`,
                            value: s.data[active]?.value ?? null,
                        }))}
                        footer={{ label: 'Total', value: totals[active] }}
                        formatValue={formatValue}
                    />
                )}
            </div>
            <TickRow dates={dates} indices={chartTicks(length)} />
        </figure>
    );
}
