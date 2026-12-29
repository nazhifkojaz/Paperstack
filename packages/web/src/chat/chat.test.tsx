import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, test, vi } from 'vitest'
import { Answer } from '@/chat/Answer'
import { type AnswerEvent, readEvents, type Step } from '@/chat/events'
import { splitQuote, withQuote } from '@/chat/quote'
import { currentStep, describeSteps, pageList } from '@/chat/steps'

const call = (tool: string, args: Record<string, unknown> = {}): Step => ({
  kind: 'tool_call',
  status: 'running',
  tool,
  args,
})
const result = (tool: string): Step => ({ kind: 'tool_result', status: 'ok', tool })

describe('an answer', () => {
  test('links the pages it cites, with the sentence they are for', async () => {
    const onCite = vi.fn()
    const text = [
      'RAG is **more factual** than BART, they say. It won in 42.7% of cases [p.6].',
      '- Two at once [p.2, p.4] and a range [pp. 6-7]',
      '- Old answers say [Page 3 · Methods 2], but [12] is a reference.',
    ].join('\n\n')
    render(<Answer text={text} onCite={onCite} />)

    const names = (await screen.findAllByRole('button')).map((button) => button.textContent)
    expect(names).toEqual(['p. 6', 'p. 2', 'p. 4', 'pp. 6–7', 'p. 3'])
    await userEvent.click(screen.getByRole('button', { name: 'p. 6' }))
    await userEvent.click(screen.getByRole('button', { name: 'pp. 6–7' }))
    expect(onCite.mock.calls).toEqual([
      [{ first: 6, last: 6, claim: 'It won in 42.7% of cases' }],
      [{ first: 6, last: 7, claim: 'Two at once  and a range' }],
    ])
  })

  test('can’t bring in pictures, HTML or scripts', async () => {
    const text =
      '![x](https://evil.test/?q=1) <img src="https://evil.test/2"> [a](javascript:alert(1)) [b](https://ok.test)'
    const { container } = render(<Answer text={text} onCite={() => undefined} />)
    expect(await screen.findByRole('link', { name: 'b' })).toHaveAttribute(
      'href',
      'https://ok.test',
    )
    expect(container.querySelector('img')).toBeNull()
    expect(screen.getByText('a')).toHaveAttribute('href', '')
  })
})

test('events are read however they are cut up', async () => {
  const text = [
    'data: {"type":"step","step":{"kind":"tool_call","status":"running"}}',
    'data: {"token":"Ü"}',
    ': still here',
    'data: {"done":true,"message_id":"1"}',
    '',
  ].join('\n\n')
  const bytes = new TextEncoder().encode(text)
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const byte of bytes) controller.enqueue(new Uint8Array([byte]))
      controller.close()
    },
  })
  const events: AnswerEvent[] = []
  for await (const event of readEvents(body)) events.push(event)
  expect(events).toMatchObject([
    { type: 'step', step: { kind: 'tool_call' } },
    { type: 'token', token: 'Ü' },
    { type: 'done', message_id: '1' },
  ])
})

test('a quote is kept in the question, and taken out again', () => {
  const content = withQuote('Is this\nright?', { text: ' It\nwon ', page: 6 })
  expect(content).toBe('Is this\nright?\n\n> It won (p. 6)')
  expect(splitQuote(content)).toEqual({ question: 'Is this\nright?', quote: 'It won (p. 6)' })
  expect(splitQuote('Is 3 > 2?')).toEqual({ question: 'Is 3 > 2?', quote: null })
  const long = withQuote('Why?', { text: 'x'.repeat(5000), page: 1 })
  expect(long.length).toBeLessThan(2600)
})

test('what it did before answering, in words', () => {
  const steps = [
    call('search_paper', { query: 'recall' }),
    result('search_paper'),
    { kind: 'grounding_nudge', status: 'ok' },
    call('search_paper', { query: 'BLEU' }),
    result('search_paper'),
    call('read_pages', { page_start: 6, page_end: 7 }),
  ]
  expect(describeSteps(steps)).toEqual({
    summary: 'Searched twice, read pages 6 and 7',
    lines: ['Searched for “recall”', 'Searched for “BLEU”', 'Read pages 6 and 7'],
  })
  expect(currentStep(steps)).toBe('Reading pages 6 and 7')
  expect(currentStep(steps.slice(0, 2))).toBe('Thinking')
  expect(describeSteps([])).toEqual({ summary: '', lines: [] })
  // The model writes these itself.
  expect(describeSteps([call('read_pages', { page_start: null })]).lines).toEqual([
    'Read some pages',
  ])
  expect(pageList([12, 3, 4, 5, 9, 9])).toBe('pages 3–5, 9 and 12')
  expect(pageList([3])).toBe('page 3')
})
