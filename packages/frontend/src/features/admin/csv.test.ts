/**
 * Tests for the CSV export helpers. Pinned here: header + row serialization,
 * nulls as empty cells (never 0), and RFC-4180-ish escaping of fields
 * containing commas, quotes, or newlines.
 */

import { describe, it, expect } from 'vitest'
import { toCsv } from './csv'

describe('toCsv', () => {
    it('emits a header row then data rows, nulls as empty cells', () => {
        expect(toCsv([{ a: 1, b: null, c: 'x' }, { a: 2, b: 0, c: 'y' }])).toBe(
            'a,b,c\n1,,x\n2,0,y\n',
        )
    })

    it('quotes fields containing commas, quotes or newlines', () => {
        const out = toCsv([{ name: 'a,b', note: 'say "hi"', nl: 'l1\nl2' }])
        expect(out).toContain('"a,b"')
        expect(out).toContain('"say ""hi"""')
        expect(out).toContain('"l1\nl2"')
    })

    it('returns an empty string for no rows', () => {
        expect(toCsv([])).toBe('')
    })
})
