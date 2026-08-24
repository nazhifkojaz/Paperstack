import { useState } from 'react';
import type {
    KeyboardEvent as ReactKeyboardEvent,
    PointerEvent as ReactPointerEvent,
    RefObject,
} from 'react';

/** Shared geometry for the mini charts. The SVG box is stretched to its
 * container (`preserveAspectRatio="none"`), so the viewBox is a pure
 * coordinate system — text never goes inside it, only shapes. */
export const W = 700;
export const H = 96;
/** Headroom above the tallest bar for the peak-label strip. */
export const PAD_TOP = 18;

/** Date-tick density: every day up to a week, ~6 evenly spaced beyond it. */
export function chartTicks(length: number): number[] {
    if (length <= 0) return [];
    if (length <= 7) return Array.from({ length }, (_, i) => i);
    const target = 6;
    return [
        ...new Set(
            Array.from({ length: target }, (_, i) => Math.round((i * (length - 1)) / (target - 1))),
        ),
    ];
}

export interface ChartPointerState {
    /** Index of the active day, or null when nothing is hovered/focused. */
    active: number | null;
    /** Tooltip anchor, relative to the chart box. */
    pointer: { x: number; y: number } | null;
    /** Spread onto the figure element. */
    pointerProps: {
        onPointerMove: (e: ReactPointerEvent) => void;
        onPointerLeave: () => void;
        onKeyDown: (e: ReactKeyboardEvent) => void;
    };
}

/**
 * One pointermove over the chart box drives everything: the active index
 * is the floor of the horizontal fraction of the sweep — no per-bar hit
 * targets. Arrows move the active index and anchor the tooltip over the
 * bar; Escape clears it. `boxRef` is the positioned element wrapping the
 * SVG (the tooltip clamps itself against it).
 */
export function useChartPointer(
    length: number,
    boxRef: RefObject<HTMLElement | null>,
): ChartPointerState {
    const [active, setActive] = useState<number | null>(null);
    const [pointer, setPointer] = useState<{ x: number; y: number } | null>(null);

    function clear() {
        setActive(null);
        setPointer(null);
    }

    function onPointerMove(e: ReactPointerEvent) {
        const el = boxRef.current;
        if (!el || length === 0) return;
        const rect = el.getBoundingClientRect();
        // Unmeasured layouts (jsdom) fall back to the centre slot, so the
        // tooltip stays testable without mocking geometry.
        const frac = rect.width > 0 ? (e.clientX - rect.left) / rect.width : 0.5;
        if (!Number.isFinite(frac)) return;
        const idx = Math.min(Math.floor(Math.min(Math.max(frac, 0), 1) * length), length - 1);
        setActive(idx);
        setPointer({ x: e.clientX - rect.left, y: e.clientY - rect.top });
    }

    function onKeyDown(e: ReactKeyboardEvent) {
        if (e.key === 'Escape') {
            clear();
            return;
        }
        if ((e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') || length === 0) return;
        e.preventDefault();
        const dir = e.key === 'ArrowRight' ? 1 : -1;
        const next =
            active == null
                ? dir === 1
                    ? 0
                    : length - 1
                : Math.min(Math.max(active + dir, 0), length - 1);
        const width = boxRef.current?.clientWidth ?? 0;
        setActive(next);
        setPointer({ x: ((next + 0.5) / length) * width, y: PAD_TOP + 8 });
    }

    return {
        // Window switches shrink the data; never keep a stale index.
        active: active != null && active < length ? active : null,
        pointer,
        pointerProps: { onPointerMove, onPointerLeave: clear, onKeyDown },
    };
}
