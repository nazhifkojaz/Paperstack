/**
 * Formatting for a credit *balance*. (The per-model multiplier that prices a
 * call has its own helper in `features/settings/creditCost.ts` — a "2× credits"
 * badge and a "142 credits left" meter are different things.)
 */

/** The API's sentinel for a tier with no ceiling, in both figures. */
export const UNLIMITED_CREDITS = -1

/**
 * A balance as a person would say it.
 *
 * Balances arrive as fractional credits — a call costing 4,300 weighted tokens
 * leaves 195.7 behind — but nobody reads a budget to one decimal place, so
 * whole credits is the default. The exception is the last credit: rounding
 * 0.4 to `0` would read as exhausted while the user can still make a call, so
 * anything under 10 keeps one decimal.
 */
export function formatCredits(credits: number): string {
    if (!Number.isFinite(credits) || credits <= 0) return '0'
    if (credits < 10) {
        return credits.toFixed(1).replace(/\.0$/, '')
    }
    return Math.round(credits).toLocaleString()
}

/** Fraction of the budget still unspent, clamped to 0–1 for a progress bar. */
export function creditsFraction(remaining: number, total: number): number {
    if (!Number.isFinite(total) || total <= 0) return 0
    return Math.min(1, Math.max(0, remaining / total))
}
