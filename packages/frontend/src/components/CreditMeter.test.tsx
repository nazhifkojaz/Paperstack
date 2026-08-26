import { render, screen } from '@/test/test-utils'
import { describe, expect, it } from 'vitest'
import { CreditMeter } from './CreditMeter'

/**
 * The five per-feature counters this replaced each read as "N/M uses". One
 * pool needs a different shape: a bar, because what matters is how much room
 * is left, not an exact count of anything.
 */
describe('CreditMeter', () => {
    it('reports the balance as whole credits against the budget', () => {
        render(<CreditMeter remaining={142.6} total={200} />)

        expect(screen.getByText(/143 \/ 200/)).toBeInTheDocument()
        const bar = screen.getByRole('progressbar')
        expect(bar).toHaveAttribute('aria-valuenow', '142.6')
        expect(bar).toHaveAttribute('aria-valuemax', '200')
    })

    it('fills the bar in proportion to what is left', () => {
        render(<CreditMeter remaining={50} total={200} />)

        expect(screen.getByRole('progressbar').firstElementChild).toHaveStyle({
            width: '25%',
        })
    })

    it('says Unlimited rather than drawing a bar that never empties', () => {
        render(<CreditMeter remaining={-1} total={-1} />)

        expect(screen.getByText('Unlimited')).toBeInTheDocument()
        expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
    })

    it('marks an exhausted budget instead of showing a quiet zero', () => {
        render(<CreditMeter remaining={0} total={200} />)

        expect(screen.getByText(/0 \/ 200/)).toHaveClass('text-destructive')
    })

    it('survives the overshoot the pre-flight gate allows', () => {
        // The gate only checks that the balance is above zero, so one call can
        // finish having cost more than was left. The stored balance floors at
        // zero, but a snapshot taken mid-flight can still read negative.
        render(<CreditMeter remaining={-30} total={200} />)

        expect(screen.getByText(/0 \/ 200/)).toBeInTheDocument()
        expect(screen.getByRole('progressbar').firstElementChild).toHaveStyle({
            width: '0%',
        })
    })
})
