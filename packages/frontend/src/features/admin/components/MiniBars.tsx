import { format } from 'date-fns';

export interface BarDatum {
    /** ISO date string for the bucket. */
    date: string;
    /** null means "the provider reported nothing" — a gap, never a zero. */
    value: number | null;
}

const W = 700;
const H = 96;
const PAD_TOP = 6;

/**
 * The console's one chart: a daily bar series drawn as plain SVG rects.
 * No chart library — the needs here (a few dozen buckets, one tone, a
 * baseline) don't justify one. Sharp corners and a hairline baseline match
 * the rest of the surface; `preserveAspectRatio="none"` stretches the plot
 * to its container while `vector-effect` keeps the baseline a true 1px.
 */
export function MiniBars({
    data,
    label,
    formatValue = String,
}: {
    data: BarDatum[];
    /** Accessible name, e.g. "LLM calls per day". */
    label: string;
    formatValue?: (value: number) => string;
}) {
    const max = Math.max(0, ...data.map((d) => d.value ?? 0));
    const slot = W / Math.max(data.length, 1);
    const barWidth = Math.max(slot * 0.62, 1);

    const tickIndices = [...new Set([0, Math.floor((data.length - 1) / 2), data.length - 1])];

    return (
        <figure className="relative m-0">
            <svg
                viewBox={`0 0 ${W} ${H}`}
                preserveAspectRatio="none"
                className="block h-24 w-full"
                role="img"
                aria-label={label}
            >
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
                            className="fill-[hsl(var(--admin-quiet))]/55"
                        >
                            <title>{`${format(new Date(d.date), 'd MMM')} · ${formatValue(d.value)}`}</title>
                        </rect>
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
            {max === 0 && (
                <span className="pointer-events-none absolute inset-x-0 top-0 flex h-24 items-center justify-center text-xs text-[hsl(var(--admin-quiet))]">
                    Nothing recorded in this window
                </span>
            )}
            <figcaption className="relative mt-1 block h-4 text-[0.6875rem] text-[hsl(var(--admin-quiet))]">
                {tickIndices.map((i) => (
                    <span
                        key={i}
                        className="admin-mono absolute top-0"
                        style={{
                            left: `${(tickIndices.indexOf(i) / (tickIndices.length - 1 || 1)) * 100}%`,
                            transform:
                                i === 0
                                    ? 'none'
                                    : i === data.length - 1
                                      ? 'translateX(-100%)'
                                      : 'translateX(-50%)',
                        }}
                    >
                        {format(new Date(data[i].date), 'd MMM')}
                    </span>
                ))}
            </figcaption>
        </figure>
    );
}
