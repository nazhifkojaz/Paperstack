import { useRef } from 'react';
import { format } from 'date-fns';
import { ChartTooltip } from './ChartTooltip';
import { H, PAD_TOP, W, chartTicks, useChartPointer } from './chartShared';

export interface BarDatum {
    /** ISO date string for the bucket. */
    date: string;
    /** null means "the provider reported nothing" — a gap, never a zero. */
    value: number | null;
}

/**
 * Hairline gridlines at 50% and 100% of the scale. SVG lines only —
 * `preserveAspectRatio="none"` would distort glyphs, so all chart text
 * lives in the HTML overlays (`ScaleOverlay`, `TickRow`).
 */
export function Gridlines() {
    const ys = [PAD_TOP, PAD_TOP + (H - PAD_TOP) / 2];
    return (
        <>
            {ys.map((y) => (
                <line
                    key={y}
                    x1={0}
                    x2={W}
                    y1={y}
                    y2={y}
                    vectorEffect="non-scaling-stroke"
                    className="stroke-[hsl(var(--admin-rule))]/70"
                />
            ))}
        </>
    );
}

/**
 * Peak label and gridline values as an HTML overlay on the chart box.
 * The SVG is exactly h-24 against a 96-unit viewBox, so viewBox
 * y-coordinates map 1:1 to pixels here.
 */
export function ScaleOverlay({
    max,
    formatValue,
}: {
    max: number;
    formatValue: (value: number) => string;
}) {
    if (max <= 0) return null;
    const halfY = PAD_TOP + (H - PAD_TOP) / 2;
    return (
        <div aria-hidden="true" className="pointer-events-none absolute inset-x-0 top-0 h-24">
            <span className="admin-eyebrow absolute left-0 top-0 text-[hsl(var(--admin-quiet))]">
                peak {formatValue(max)}
            </span>
            {[PAD_TOP, halfY].map((top) => (
                <span
                    key={top}
                    className="admin-mono absolute left-0 bg-background pr-1 text-[0.6875rem] leading-none text-[hsl(var(--admin-quiet))]"
                    style={{ top, transform: 'translateY(-50%)' }}
                >
                    {formatValue(top === PAD_TOP ? max : max / 2)}
                </span>
            ))}
        </div>
    );
}

/** Date ticks under the chart, anchored to each day's slot centre. */
export function TickRow({ dates, indices }: { dates: string[]; indices: number[] }) {
    const n = Math.max(dates.length, 1);
    return (
        <figcaption className="relative mt-1 block h-4 text-[0.6875rem] text-[hsl(var(--admin-quiet))]">
            {indices.map((i) => (
                <span
                    key={i}
                    className="admin-mono absolute top-0 -translate-x-1/2 whitespace-nowrap"
                    style={{ left: `${((i + 0.5) / n) * 100}%` }}
                >
                    {format(new Date(dates[i]), 'd MMM')}
                </span>
            ))}
        </figcaption>
    );
}

/**
 * The console's daily bar chart: plain SVG rects, no chart library. One
 * pointermove over the figure resolves the active day (no per-bar hit
 * targets); the tooltip follows the pointer with zero delay — the old
 * native `<title>` was delayed ~1s by browsers. The active bar
 * brightens while the rest dim, and Arrow keys/Esc drive the same state
 * from the keyboard. `role="img"` carries a peak + window-total summary
 * so the a11y story survives the loss of the native title.
 *
 * With `errorData`, a destructive-red cap is drawn on top of each bar,
 * its height the errors' share of that day's value on the *same* scale —
 * an error overlay that never invents a second axis. The tooltip then
 * lists the error count and the day's error rate.
 */
export function MiniBars({
    data,
    label,
    formatValue = String,
    color = '--admin-chart-1',
    errorData,
    errorLabel = 'Errors',
}: {
    data: BarDatum[];
    /** Accessible name, e.g. "LLM calls per day". */
    label: string;
    formatValue?: (value: number) => string;
    /** CSS custom-property name for the bar colour. */
    color?: string;
    /** Per-day error counts aligned to `data`; draws a red cap on bars. */
    errorData?: BarDatum[];
    /** Tooltip label for the error series. */
    errorLabel?: string;
}) {
    const boxRef = useRef<HTMLDivElement>(null);
    const { active, pointer, pointerProps } = useChartPointer(data.length, boxRef);

    const max = Math.max(0, ...data.map((d) => d.value ?? 0));
    const slot = W / Math.max(data.length, 1);
    const barWidth = Math.max(slot * 0.62, 1);
    const total = data.reduce((sum, d) => sum + (d.value ?? 0), 0);
    const totalErrors = errorData
        ? errorData.reduce((sum, d) => sum + (d.value ?? 0), 0)
        : 0;
    let peak = 0;
    let peakDate: string | null = null;
    for (const d of data) {
        if (d.value != null && d.value > peak) {
            peak = d.value;
            peakDate = d.date;
        }
    }
    const fill = `hsl(var(${color}))`;
    const errorFill = 'hsl(var(--destructive))';

    const activeError =
        errorData && active != null ? (errorData[active]?.value ?? null) : null;
    const activeValue = active != null ? data[active]?.value ?? null : null;
    const activeRate =
        activeError != null && activeValue != null && activeValue > 0
            ? `${Math.round((activeError / activeValue) * 1000) / 10}%`
            : undefined;

    return (
        <figure
            className="relative m-0 cursor-crosshair focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[hsl(var(--admin-quiet))]"
            tabIndex={0}
            {...pointerProps}
        >
            <div ref={boxRef} className="relative">
                <svg
                    viewBox={`0 0 ${W} ${H}`}
                    preserveAspectRatio="none"
                    className="block h-24 w-full"
                    role="img"
                    aria-label={
                        peakDate
                            ? `${label}: peak ${formatValue(peak)} on ${format(new Date(peakDate), 'd MMM')}, ${formatValue(total)} in the window${totalErrors > 0 ? `, ${formatValue(totalErrors)} errored` : ''}`
                            : `${label}: nothing recorded in this window`
                    }
                >
                    {max > 0 && <Gridlines />}
                    {data.map((d, i) => {
                        if (d.value == null || max === 0) return null;
                        const h = Math.max((d.value / max) * (H - PAD_TOP), 1.5);
                        return (
                            <rect
                                key={d.date}
                                x={i * slot + (slot - barWidth) / 2}
                                y={H - h}
                                width={barWidth}
                                height={h}
                                fill={fill}
                                fillOpacity={active == null ? 0.55 : active === i ? 1 : 0.35}
                                className="transition-[fill-opacity] duration-100"
                            />
                        );
                    })}
                    {errorData &&
                        max > 0 &&
                        data.map((d, i) => {
                            const er = errorData[i]?.value;
                            if (d.value == null || er == null || er <= 0) return null;
                            const h = Math.max((d.value / max) * (H - PAD_TOP), 1.5);
                            const capH = Math.min(Math.max((er / max) * (H - PAD_TOP), 1.5), h);
                            return (
                                <rect
                                    key={`${d.date}-err`}
                                    x={i * slot + (slot - barWidth) / 2}
                                    y={H - h}
                                    width={barWidth}
                                    height={capH}
                                    fill={errorFill}
                                    fillOpacity={active == null ? 0.85 : active === i ? 1 : 0.45}
                                    className="transition-[fill-opacity] duration-100"
                                />
                            );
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
                        date={data[active].date}
                        rows={[
                            { label, color: fill, value: data[active].value },
                            ...(errorData
                                ? [
                                      {
                                          label: errorLabel,
                                          color: errorFill,
                                          value: activeError,
                                      },
                                  ]
                                : []),
                        ]}
                        footer={
                            errorData && activeRate
                                ? {
                                      label: 'Error rate',
                                      value: activeError,
                                      display: activeRate,
                                  }
                                : undefined
                        }
                        formatValue={formatValue}
                    />
                )}
            </div>
            <TickRow dates={data.map((d) => d.date)} indices={chartTicks(data.length)} />
        </figure>
    );
}
