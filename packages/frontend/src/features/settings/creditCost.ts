/**
 * How a model's credit multiplier reads in the picker.
 *
 * The value arrives from a NUMERIC(6,2) column, so 2 comes over the wire as
 * `2` but an admin-tuned 1.50 comes over as `1.5` — both have to render
 * without a stray trailing zero, and neither should ever show as `2.00×`.
 */
export function formatCreditMultiplier(multiplier: number): string {
    if (!Number.isFinite(multiplier) || multiplier <= 0) return '1×'
    // Two decimals is the column's precision; strip what the value doesn't use.
    const fixed = multiplier.toFixed(2).replace(/\.?0+$/, '')
    return `${fixed}×`
}

/**
 * Label for the cost badge next to a model, or null when there is nothing
 * worth saying — BYOK models spend the user's own key, not their credits.
 */
export function creditBadgeLabel(model: {
    requires_byok: boolean
    credit_multiplier: number
}): string | null {
    if (model.requires_byok) return null
    return `${formatCreditMultiplier(model.credit_multiplier)} credits`
}
