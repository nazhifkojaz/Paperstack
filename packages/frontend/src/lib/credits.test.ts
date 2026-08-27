import { describe, it, expect } from 'vitest'
import { creditsFraction, formatCredits, UNLIMITED_CREDITS } from './credits'

describe('formatCredits', () => {
    it('rounds a comfortable balance to whole credits', () => {
        // 142.6 of 200 is the honest reading of 142,600 millicredits, but
        // nobody reads a budget to one decimal place.
        expect(formatCredits(142.6)).toBe('143')
        expect(formatCredits(200)).toBe('200')
    })

    it('groups thousands so a paid budget stays readable', () => {
        expect(formatCredits(2000)).toBe('2,000')
    })

    it('keeps one decimal on the last credit', () => {
        // Rounding 0.4 to "0" would read as exhausted while a call is still
        // affordable.
        expect(formatCredits(0.4)).toBe('0.4')
        expect(formatCredits(9.5)).toBe('9.5')
    })

    it('drops a trailing .0 under the decimal threshold', () => {
        expect(formatCredits(3)).toBe('3')
    })

    it('shows a spent or nonsensical balance as zero', () => {
        expect(formatCredits(0)).toBe('0')
        expect(formatCredits(-5)).toBe('0')
        expect(formatCredits(Number.NaN)).toBe('0')
    })
})

describe('creditsFraction', () => {
    it('is the share of the budget still unspent', () => {
        expect(creditsFraction(50, 200)).toBe(0.25)
    })

    it('clamps to 0–1 so a bar never overruns its track', () => {
        // The gate is pre-flight, so one call can overshoot into the negative
        // before the balance floors at zero.
        expect(creditsFraction(-10, 200)).toBe(0)
        expect(creditsFraction(300, 200)).toBe(1)
    })

    it('is zero for an unlimited or unset total', () => {
        expect(creditsFraction(-1, UNLIMITED_CREDITS)).toBe(0)
        expect(creditsFraction(10, 0)).toBe(0)
    })
})
