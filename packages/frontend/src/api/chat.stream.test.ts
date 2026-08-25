import { afterEach, describe, expect, it, vi } from 'vitest'
import { streamChat, type AgentStep, type StreamDone } from './chat'

function sseResponse(events: object[], trailer = ''): Response {
  const body = events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join('') + trailer
  return new Response(body, { status: 200 })
}

function mockFetch(response: Response) {
  const fetchMock = vi.fn().mockResolvedValue(response)
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

async function runStream(response: Response) {
  mockFetch(response)
  const tokens: string[] = []
  const steps: AgentStep[] = []
  const dones: StreamDone[] = []
  const errors: Error[] = []
  await streamChat({
    conversationId: 'conversation-1',
    message: 'question',
    onToken: (t) => tokens.push(t),
    onStep: (s) => steps.push(s),
    onDone: (d) => dones.push(d),
    onError: (e) => errors.push(e),
  })
  return { tokens, steps, dones, errors }
}

describe('streamChat', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('parses a typed agent stream: steps, tokens, and a done with trace and mode', async () => {
    const callStep = { n: 1, kind: 'tool_call', tool: 'search_paper', args: { query: 'ablation' }, status: 'running' }
    const resultStep = { n: 1, kind: 'tool_result', tool: 'search_paper', status: 'ok', summary: '3 chunks, page 4', duration_ms: 210 }
    const { tokens, steps, dones, errors } = await runStream(
      sseResponse([
        { type: 'step', step: callStep },
        { type: 'step', step: resultStep },
        { type: 'token', token: 'The ' },
        { type: 'token', token: 'answer.' },
        {
          type: 'done',
          done: true,
          message_id: 'assistant-1',
          context_chunks: [{ chunk_id: 'c1', page_number: 4, snippet: 's' }],
          agent_steps: [callStep, resultStep],
          mode: 'agent',
        },
      ]),
    )

    expect(errors).toEqual([])
    expect(steps).toEqual([callStep, resultStep])
    expect(tokens.join('')).toBe('The answer.')
    expect(dones).toEqual([
      {
        messageId: 'assistant-1',
        chunks: [{ chunk_id: 'c1', page_number: 4, snippet: 's' }],
        providerFallback: false,
        agentSteps: [callStep, resultStep],
        mode: 'agent',
      },
    ])
  })

  it('parses a legacy one-shot stream without typed fields', async () => {
    const { tokens, steps, dones, errors } = await runStream(
      sseResponse([
        { token: 'Hello' },
        { done: true, message_id: 'assistant-2', context_chunks: [], provider_fallback: true },
      ]),
    )

    expect(errors).toEqual([])
    expect(steps).toEqual([])
    expect(tokens).toEqual(['Hello'])
    expect(dones).toEqual([
      {
        messageId: 'assistant-2',
        chunks: [],
        providerFallback: true,
        agentSteps: null,
        mode: null,
      },
    ])
  })

  it('stops on an error event and skips malformed lines', async () => {
    const { tokens, dones, errors } = await runStream(
      sseResponse(
        [{ token: 'partial' }],
        'data: not-json\n\ndata: {"type": "error", "error": "rate limited", "code": "rate_limited"}\n\ndata: {"token": "never"}\n\n',
      ),
    )

    expect(tokens).toEqual(['partial'])
    expect(errors).toHaveLength(1)
    expect(errors[0].message).toBe('rate limited')
    expect(dones).toEqual([])
  })
})
