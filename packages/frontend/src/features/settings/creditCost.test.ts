import { describe, it, expect } from 'vitest'
import { creditBadgeLabel, formatCreditMultiplier } from './creditCost'

describe('formatCreditMultiplier', () => {
    it('renders whole multipliers without decimals', () => {
        expect(formatCreditMultiplier(1)).toBe('1×')
        expect(formatCreditMultiplier(3)).toBe('3×')
    })

    it('keeps the decimals an admin actually used', () => {
        expect(formatCreditMultiplier(1.5)).toBe('1.5×')
        expect(formatCreditMultiplier(2.25)).toBe('2.25×')
    })

    it('falls back to 1× for values the catalog should never hold', () => {
        expect(formatCreditMultiplier(0)).toBe('1×')
        expect(formatCreditMultiplier(-2)).toBe('1×')
        expect(formatCreditMultiplier(Number.NaN)).toBe('1×')
    })
})

describe('creditBadgeLabel', () => {
    it('prices app-key models', () => {
        expect(creditBadgeLabel({ requires_byok: false, credit_multiplier: 3 })).toBe(
            '3× credits',
        )
    })

    it('says nothing for BYOK models — they spend the user’s own key', () => {
        expect(creditBadgeLabel({ requires_byok: true, credit_multiplier: 1 })).toBeNull()
    })
})
