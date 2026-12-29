import type { ContextChunkResponse } from 'api-client'

/** Something the assistant did before it answered, such as searching the paper. */
export type Step = {
  kind: string
  status: string
  tool?: string
  args?: Record<string, unknown> | null
}

/** What the server sends while it answers. */
export type AnswerEvent =
  | { type: 'step'; step: Step }
  | { type: 'token'; token: string }
  | {
      type: 'done'
      message_id: string
      agent_steps?: Step[] | null
      /** The passages that the answer is based on. */
      context_chunks?: ContextChunkResponse[] | null
    }
  | { type: 'error'; error: string }

const DATA = 'data: '

/** The events in an answer that is still coming in. */
export async function* readEvents(
  body: ReadableStream<Uint8Array>,
): AsyncGenerator<AnswerEvent> {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let rest = ''
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) return
      rest += decoder.decode(value, { stream: true })
      const parts = rest.split('\n\n')
      rest = parts.pop() ?? ''
      for (const part of parts) {
        if (part.startsWith(DATA)) yield readEvent(part.slice(DATA.length))
      }
    }
  } finally {
    await reader.cancel().catch(() => undefined)
  }
}

/** Short answers come without a type. */
function readEvent(json: string): AnswerEvent {
  const event = JSON.parse(json) as { type?: string; done?: true; token?: string }
  const type = event.type ?? (event.done ? 'done' : 'token' in event ? 'token' : 'error')
  return { ...event, type } as AnswerEvent
}
