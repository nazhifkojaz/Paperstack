/**
 * Tests for the dashboard chart toolkit. jsdom layouts are unmeasured
 * (zero-width rects), so the pointer hook falls back to the centre
 * slot — hover tests rely on that deterministic index rather than
 * mocking geometry.
 *
 * Contracts pinned here: the tooltip is instant HTML (no native
 * <title> anywhere), null tokens are "not reported" (— / a gap, never
 * 0), the zero-max empty state survives, and the stacked variant shows
 * a legend plus per-series tooltip rows with a total.
 */

import { describe, it, expect } from 'vitest'
import { render, screen, fireEvent, within } from '@testing-library/react'
import { MiniBars } from './MiniBars'
import { MiniStackedBars } from './MiniStackedBars'

const compact = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 })
const fmt = (v: number) => compact.format(v)

function iso(offset: number): string {
    const d = new Date()
    d.setUTCDate(d.getUTCDate() - offset)
    d.setUTCHours(0, 0, 0, 0)
    return d.toISOString()
}

function figureOf(container: HTMLElement): Element {
    const figure = container.querySelector('figure')
    expect(figure).not.toBeNull()
    return figure as Element
}

describe('MiniBars', () => {
    // Index 3 (the centre slot of 7 under jsdom) is the 1,234 peak day;
    // index 4 is null.
    const data = [
        { date: iso(6), value: 10 },
        { date: iso(5), value: 20 },
        { date: iso(4), value: 30 },
        { date: iso(3), value: 1234 },
        { date: iso(2), value: 40 },
        { date: iso(1), value: 10 },
        { date: iso(0), value: 5 },
    ]

    it('shows an instant tooltip on hover with the formatted value, and no native title', () => {
        const { container } = render(<MiniBars data={data} label="LLM calls per day" formatValue={fmt} />)

        fireEvent.pointerMove(figureOf(container), { clientX: 120, clientY: 24 })

        const tooltip = screen.getByRole('tooltip')
        expect(within(tooltip).getByText('1.2K')).toBeInTheDocument()
        expect(within(tooltip).getByText('LLM calls per day')).toBeInTheDocument()
        // The native <title> (and any title attribute) is gone — it was
        // the delayed OS-styled hover hint this component replaces.
        expect(container.querySelector('title')).toBeNull()
        expect(container.querySelector('[title]')).toBeNull()
    })

    it('renders "—" in the tooltip for a null day, never 0', () => {
        const two = [
            { date: iso(1), value: 7 },
            { date: iso(0), value: null },
        ]
        const { container } = render(<MiniBars data={two} label="x per day" formatValue={fmt} />)

        fireEvent.pointerMove(figureOf(container), { clientX: 10, clientY: 10 })

        const tooltip = screen.getByRole('tooltip')
        expect(within(tooltip).getAllByText('—')).toHaveLength(1)
        expect(within(tooltip).queryByText('0')).toBeNull()
    })

    it('moves the active day with Arrow keys and clears it with Escape', () => {
        const { container } = render(<MiniBars data={data} label="x per day" formatValue={fmt} />)
        const figure = figureOf(container)

        expect(screen.queryByRole('tooltip')).toBeNull()
        fireEvent.keyDown(figure, { key: 'ArrowRight' })
        expect(screen.getByRole('tooltip')).toBeInTheDocument()
        // Right x4 lands on index 3 — the 1.2K peak day.
        fireEvent.keyDown(figure, { key: 'ArrowRight' })
        fireEvent.keyDown(figure, { key: 'ArrowRight' })
        fireEvent.keyDown(figure, { key: 'ArrowRight' })
        expect(within(screen.getByRole('tooltip')).getByText('1.2K')).toBeInTheDocument()
        // From nothing, ArrowLeft starts at the last day.
        fireEvent.keyDown(figure, { key: 'Escape' })
        expect(screen.queryByRole('tooltip')).toBeNull()
        fireEvent.keyDown(figure, { key: 'ArrowLeft' })
        expect(within(screen.getByRole('tooltip')).getByText('5')).toBeInTheDocument()
    })

    it('leaves a gap for null days, draws a scale, and keeps an aria summary', () => {
        const withGap = data.map((d, i) => (i === 4 ? { ...d, value: null } : d))
        const { container } = render(<MiniBars data={withGap} label="x per day" formatValue={fmt} />)

        // 6 non-null days render bars; null days render nothing.
        expect(container.querySelectorAll('rect')).toHaveLength(6)
        // Two hairline gridlines plus the baseline.
        expect(container.querySelectorAll('line')).toHaveLength(3)
        expect(screen.getByText('peak 1.2K')).toBeInTheDocument()
        expect(container.querySelector('svg')?.getAttribute('aria-label')).toMatch(
            /peak 1\.2K on .*?, 1\.3K in the window$/,
        )
    })

    it('keeps the zero-max "Nothing recorded" state', () => {
        render(
            <MiniBars
                data={[
                    { date: iso(1), value: null },
                    { date: iso(0), value: 0 },
                ]}
                label="x per day"
            />,
        )
        expect(screen.getByText('Nothing recorded in this window')).toBeInTheDocument()
    })
})

describe('MiniBars error overlay', () => {
    const data = [
        { date: iso(2), value: 10 },
        { date: iso(1), value: 20 },
        { date: iso(0), value: 40 },
    ]
    // Index 1 (the jsdom centre slot) carries errors → a 50% rate.
    const errorData = [
        { date: iso(2), value: 1 },
        { date: iso(1), value: 10 },
        { date: iso(0), value: null },
    ]

    it('draws a destructive-red cap on bars with errors, nothing for null', () => {
        const { container } = render(
            <MiniBars data={data} label="calls" errorData={errorData} formatValue={fmt} />,
        )

        // 3 bars + 2 error caps (index 0 and 1; index 2 reports none).
        expect(container.querySelectorAll('rect')).toHaveLength(5)
        const caps = Array.from(container.querySelectorAll('rect')).filter(
            (r) => r.getAttribute('fill') === 'hsl(var(--destructive))',
        )
        expect(caps).toHaveLength(2)
    })

    it('lists the error count and error rate in the tooltip, "—" for unreported', () => {
        const { container } = render(
            <MiniBars data={data} label="calls" errorData={errorData} formatValue={fmt} />,
        )

        // Centre slot of 3 days → index 1: 20 calls, 10 errored → 50%.
        fireEvent.pointerMove(figureOf(container), { clientX: 120, clientY: 24 })

        const tooltip = screen.getByRole('tooltip')
        expect(within(tooltip).getByText('Errors')).toBeInTheDocument()
        expect(within(tooltip).getByText('10')).toBeInTheDocument()
        expect(within(tooltip).getByText('Error rate')).toBeInTheDocument()
        expect(within(tooltip).getByText('50%')).toBeInTheDocument()
    })

    it('shows an em dash for an unreported error day, no rate', () => {
        const { container } = render(
            <MiniBars data={data} label="calls" errorData={errorData} formatValue={fmt} />,
        )
        // ArrowRight from nothing lands on index 0 (errors = 1, not null)…
        // move twice to land on index 2 where errors are null.
        fireEvent.keyDown(figureOf(container), { key: 'ArrowRight' })
        fireEvent.keyDown(figureOf(container), { key: 'ArrowRight' })
        fireEvent.keyDown(figureOf(container), { key: 'ArrowRight' })

        const tooltip = screen.getByRole('tooltip')
        expect(within(tooltip).getAllByText('—')).toHaveLength(1)
        expect(within(tooltip).queryByText('Error rate')).toBeNull()
    })
})

describe('MiniStackedBars', () => {
    const dates = [iso(3), iso(2), iso(1), iso(0)]
    const series = [
        {
            label: 'Input',
            color: '--admin-chart-1',
            data: [
                { date: dates[0], value: 100 },
                { date: dates[1], value: null },
                { date: dates[2], value: 50 },
                { date: dates[3], value: 20 },
            ],
        },
        {
            label: 'Output',
            color: '--admin-chart-2',
            data: [
                { date: dates[0], value: 40 },
                { date: dates[1], value: null },
                { date: dates[2], value: null },
                { date: dates[3], value: 5 },
            ],
        },
        {
            label: 'Cached',
            color: '--admin-chart-3',
            data: [
                { date: dates[0], value: null },
                { date: dates[1], value: null },
                { date: dates[2], value: 10 },
                { date: dates[3], value: null },
            ],
        },
    ]

    it('renders a legend row for every series', () => {
        render(<MiniStackedBars series={series} label="Tokens per day" formatValue={fmt} />)
        expect(screen.getByText('Input')).toBeInTheDocument()
        expect(screen.getByText('Output')).toBeInTheDocument()
        expect(screen.getByText('Cached')).toBeInTheDocument()
    })

    it('stacks reported series, gaps all-null days, and scales to the peak day total', () => {
        const { container } = render(
            <MiniStackedBars series={series} label="Tokens per day" formatValue={fmt} />,
        )
        // Day 0: input+output, day 1: all null → gap, day 2: input+cached,
        // day 3: input+output.
        expect(container.querySelectorAll('rect')).toHaveLength(6)
        // Peak is the day total (140), not any single series.
        expect(screen.getByText('peak 140')).toBeInTheDocument()
        expect(container.querySelectorAll('line')).toHaveLength(3)
    })

    it('lists every series and the stacked total in the tooltip, "—" for unreported', () => {
        const { container } = render(
            <MiniStackedBars series={series} label="Tokens per day" formatValue={fmt} />,
        )

        fireEvent.pointerMove(figureOf(container), { clientX: 60, clientY: 24 })

        // Centre slot of 4 days → index 2: input 50, output null, cached 10.
        const tooltip = screen.getByRole('tooltip')
        for (const label of ['Input', 'Output', 'Cached', 'Total']) {
            expect(within(tooltip).getByText(label)).toBeInTheDocument()
        }
        expect(within(tooltip).getByText('50')).toBeInTheDocument()
        expect(within(tooltip).getByText('10')).toBeInTheDocument()
        expect(within(tooltip).getByText('60')).toBeInTheDocument()
        expect(within(tooltip).getAllByText('—')).toHaveLength(1)
        expect(container.querySelector('title')).toBeNull()
    })

    it('keeps the zero-max "Nothing recorded" state when nothing is reported', () => {
        const empty = series.map((s) => ({
            ...s,
            data: s.data.map((d) => ({ ...d, value: null })),
        }))
        render(<MiniStackedBars series={empty} label="Tokens per day" formatValue={fmt} />)
        expect(screen.getByText('Nothing recorded in this window')).toBeInTheDocument()
    })
})
