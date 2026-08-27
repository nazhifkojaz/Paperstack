import { describe, it, expect, vi } from 'vitest'
import { renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useRefreshCreditsWhenIdle } from './autoHighlight'

/**
 * Summaries and collection insights are queued, not synchronous: the POST
 * returns `generating` and the credits are spent by the background task
 * afterwards. Refetching on the mutation alone reads a balance that has not
 * moved, so the meter — and the AutoHighlightButton gate computed from it —
 * kept offering a budget that was already spent.
 */
describe('useRefreshCreditsWhenIdle', () => {
    function setup() {
        const queryClient = new QueryClient({
            defaultOptions: { queries: { retry: false, gcTime: 0 } },
        })
        const invalidate = vi.spyOn(queryClient, 'invalidateQueries')
        const wrapper = ({ children }: { children: React.ReactNode }) => (
            <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
        )
        return { wrapper, invalidate }
    }

    it('refetches the credit meter when a generation finishes', () => {
        const { wrapper, invalidate } = setup()
        const { rerender } = renderHook(
            ({ active }) => useRefreshCreditsWhenIdle(active),
            { wrapper, initialProps: { active: true } },
        )

        expect(invalidate).not.toHaveBeenCalled()
        rerender({ active: false })

        expect(invalidate).toHaveBeenCalledWith({
            queryKey: ['auto-highlight-quota'],
        })
    })

    it('does not refetch while the generation is still running', () => {
        const { wrapper, invalidate } = setup()
        const { rerender } = renderHook(
            ({ active }) => useRefreshCreditsWhenIdle(active),
            { wrapper, initialProps: { active: true } },
        )

        rerender({ active: true })

        expect(invalidate).not.toHaveBeenCalled()
    })

    it('does not refetch when nothing was ever running', () => {
        const { wrapper, invalidate } = setup()
        const { rerender } = renderHook(
            ({ active }) => useRefreshCreditsWhenIdle(active),
            { wrapper, initialProps: { active: false } },
        )

        rerender({ active: false })

        expect(invalidate).not.toHaveBeenCalled()
    })
})
