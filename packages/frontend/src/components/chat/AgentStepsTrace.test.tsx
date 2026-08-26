import { describe, expect, it } from 'vitest'
import { fireEvent, render, screen } from '@/test/test-utils'
import type { AgentStep } from '@/api/chat'
import { AgentStepsTrace } from './AgentStepsTrace'

const searchCall = (query: string): AgentStep => ({
  n: 1,
  kind: 'tool_call',
  tool: 'search_paper',
  args: { query },
  status: 'running',
})

const searchResult = (summary: string, status = 'ok'): AgentStep => ({
  n: 1,
  kind: 'tool_result',
  tool: 'search_paper',
  status,
  summary,
  duration_ms: 412,
})

describe('AgentStepsTrace', () => {
  it('renders nothing when there are no steps', () => {
    const { container } = render(<AgentStepsTrace steps={[]} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('summarizes searches and page reads in one collapsed line', () => {
    render(
      <AgentStepsTrace
        steps={[
          searchCall('ablation'),
          searchResult('3 chunks, page 4'),
          searchCall('baseline setup'),
          searchResult('2 chunks, page 6'),
          { n: 2, kind: 'tool_call', tool: 'read_pages', args: { page_start: 3, page_end: 4 }, status: 'running' },
          { n: 2, kind: 'tool_result', tool: 'read_pages', status: 'ok', summary: '5 chunks, pages 3–4', duration_ms: 90 },
        ]}
      />,
    )

    expect(screen.getByText('Searched ×2 · read pages 3–4')).toBeInTheDocument()
  })

  it('expands into paired per-step rows with query, result summary, and duration', () => {
    render(
      <AgentStepsTrace steps={[searchCall('ablation'), searchResult('3 chunks, page 4')]} />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Agent activity' }))

    expect(screen.getByText('Searched this paper')).toBeInTheDocument()
    expect(screen.getByText('“ablation” — 3 chunks, page 4')).toBeInTheDocument()
    expect(screen.getByText('412ms')).toBeInTheDocument()
    // One row, not one per raw record
    expect(screen.getAllByRole('listitem')).toHaveLength(1)
  })

  it('shows the current action while the last call is still running', () => {
    render(<AgentStepsTrace steps={[searchCall('ablation')]} isStreaming />)

    expect(screen.getByText('Searching this paper…')).toBeInTheDocument()
  })

  it('marks an unresolved call as interrupted once streaming ends', () => {
    render(<AgentStepsTrace steps={[searchCall('ablation')]} />)

    expect(screen.getByText('Searched')).toBeInTheDocument()

    // A call with no result never completed, and must not read as if it did.
    fireEvent.click(screen.getByRole('button', { name: 'Agent activity' }))
    expect(screen.getByText('interrupted')).toBeInTheDocument()
  })

  it('keeps disjoint page reads disjoint in the collapsed line', () => {
    render(
      <AgentStepsTrace
        steps={[
          { n: 1, kind: 'tool_call', tool: 'read_pages', args: { page_start: 1, page_end: 2 }, status: 'running' },
          { n: 1, kind: 'tool_result', tool: 'read_pages', status: 'ok', summary: 'ok', duration_ms: 10 },
          { n: 2, kind: 'tool_call', tool: 'read_pages', args: { page_start: 20, page_end: 21 }, status: 'running' },
          { n: 2, kind: 'tool_result', tool: 'read_pages', status: 'ok', summary: 'ok', duration_ms: 10 },
        ]}
      />,
    )

    // Four pages were read, not twenty-one.
    expect(screen.getByText('Read pages 1–2, 20–21')).toBeInTheDocument()
  })

  it('merges adjacent page reads', () => {
    render(
      <AgentStepsTrace
        steps={[
          { n: 1, kind: 'tool_call', tool: 'read_pages', args: { page_start: 3, page_end: 4 }, status: 'running' },
          { n: 1, kind: 'tool_result', tool: 'read_pages', status: 'ok', summary: 'ok', duration_ms: 10 },
          { n: 2, kind: 'tool_call', tool: 'read_pages', args: { page_start: 5, page_end: 6 }, status: 'running' },
          { n: 2, kind: 'tool_result', tool: 'read_pages', status: 'ok', summary: 'ok', duration_ms: 10 },
        ]}
      />,
    )

    expect(screen.getByText('Read pages 3–6')).toBeInTheDocument()
  })

  it('ignores a null page_start instead of reading it as page 0', () => {
    render(
      <AgentStepsTrace
        steps={[
          { n: 1, kind: 'tool_call', tool: 'read_pages', args: { page_start: null }, status: 'running' },
          { n: 1, kind: 'tool_result', tool: 'read_pages', status: 'error', summary: 'bad args', duration_ms: 2 },
          { n: 2, kind: 'tool_call', tool: 'read_pages', args: { page_start: 7, page_end: 9 }, status: 'running' },
          { n: 2, kind: 'tool_result', tool: 'read_pages', status: 'ok', summary: 'ok', duration_ms: 10 },
        ]}
      />,
    )

    // Number(null) is 0, which would otherwise drag the span down to 0–9.
    expect(screen.getByText('Read pages 7–9 · 1 call failed')).toBeInTheDocument()
  })

  it('labels a tool-free finalize as such, not as the intent gate', () => {
    render(
      <AgentStepsTrace
        steps={[
          {
            n: 1,
            kind: 'ungrounded_finalize',
            status: 'short_circuit',
            summary: 'no grounded context after agent run',
          },
        ]}
      />,
    )

    expect(screen.getByText('Ungrounded')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Agent activity' }))
    expect(screen.getByText('Answered without consulting sources')).toBeInTheDocument()
  })

  it('counts failed calls in the summary and marks the row', () => {
    render(
      <AgentStepsTrace
        steps={[searchCall('ablation'), searchResult('backend unavailable', 'error')]}
      />,
    )

    expect(screen.getByText('Searched · 1 call failed')).toBeInTheDocument()
  })

  it('surfaces harness notes like the intent gate', () => {
    render(
      <AgentStepsTrace
        steps={[{ n: 0, kind: 'intent_gate', status: 'short_circuit', summary: 'general-knowledge question' }]}
      />,
    )

    expect(screen.getByText('Off-scope')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Agent activity' }))
    expect(screen.getByText('Off-scope question')).toBeInTheDocument()
    expect(screen.getByText('general-knowledge question')).toBeInTheDocument()
  })
})
