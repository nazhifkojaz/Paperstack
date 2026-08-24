/**
 * Tests for the admin API module's shared helpers.
 */

import { describe, it, expect } from 'vitest'
import { parseDays } from './admin'

describe('parseDays', () => {
    it('accepts 7, 30 and 90', () => {
        expect(parseDays('7')).toBe(7)
        expect(parseDays('30')).toBe(30)
        expect(parseDays('90')).toBe(90)
    })

    it('falls back to 7 for anything unrecognised', () => {
        expect(parseDays(null)).toBe(7)
        expect(parseDays('')).toBe(7)
        expect(parseDays('14')).toBe(7)
        expect(parseDays('nope')).toBe(7)
    })
})
