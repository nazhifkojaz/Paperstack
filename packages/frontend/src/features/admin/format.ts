/** Number formatting shared by the dashboard and the detail pages.
 *  The null contract lives here too: null tokens are "not reported"
 *  and render as an em dash, never 0. */

const compact = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 })

/** null means "the provider reported nothing" — it is never rendered as 0. */
export function num(value: number | null | undefined): string {
    return value == null ? '—' : compact.format(value)
}

export function latency(ms: number | null): string {
    if (ms == null) return '—'
    return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`
}
