import { createMemoryHistory } from '@tanstack/react-router'
import { act, render } from '@testing-library/react'
import type { Library, Paper, UserResponse } from 'api-client'
import { vi } from 'vitest'
import { App } from '@/App'

export type Call = { method: string; path: string; query: URLSearchParams; body: unknown }
/** What the API answers, or a function that works it out from the call. */
type Handler = object | undefined | ((call: Call) => unknown)

/** An answer with another status than 200. */
export class Refusal {
  readonly status: number
  readonly detail: string
  constructor(status: number, detail = 'No') {
    this.status = status
    this.detail = detail
  }
}

export const ada: UserResponse = {
  id: 'ada',
  username: 'ada',
  display_name: 'Ada Lovelace',
  storage_provider: 'github',
  profile_completed: true,
}

export function library(change: Partial<Library> = {}): Library {
  return { papers: 1, reading: 0, unfiled: 1, collections: [], ...change }
}

export function paper(change: Partial<Paper> = {}): Paper {
  return {
    id: '00000000-0000-4000-8000-000000000001',
    key: 'lewis2020',
    title: 'Retrieval-Augmented Generation',
    authors: ['Lewis', 'Perez', 'Piktus'],
    author_count: 12,
    year: 2020,
    doi: null,
    about: 'Pairs a text generator with a searchable index.',
    summary: 'ready',
    state: 'ready',
    problem: null,
    source_url: null,
    has_file: true,
    pages: 19,
    last_page: 6,
    highlights: [],
    collections: [],
    added_at: '2026-01-01T00:00:00Z',
    ...change,
  }
}

export function page(...papers: Paper[]) {
  return { total: papers.length, papers }
}

const ours = { source: 'paperstack', model: 'paper-fast', label: 'PaperFast' }

/** Shows the app at an address. Answers calls of the API like the server would. */
export function openApp(address: string, handlers: Record<string, Handler> = {}) {
  const calls: Call[] = []
  const all: Record<string, Handler> = {
    'GET /v1/auth/me': ada,
    'GET /v2/about': {
      operator: 'Charles Babbage',
      contact: 'help@example.org',
      hosting: 'Everything is on a server in Finland.',
      source_url: 'https://example.org/source',
    },
    'GET /v2/library': library(),
    'GET /v2/papers': page(paper()),
    'GET /v2/passages': [],
    'GET /v1/auto-highlight/quota': { credits_remaining: 62.4, credits_total: 100 },
    'GET /v1/settings/llm-preferences': { conversation: ours, analysis: ours },
    ...handlers,
  }

  vi.stubGlobal('fetch', async (request: Request) => {
    const url = new URL(request.url)
    const type = request.headers.get('content-type') ?? ''
    const call: Call = {
      method: request.method,
      path: url.pathname,
      query: url.searchParams,
      body: type.includes('json') ? await request.json() : null,
    }
    const name = `${call.method} ${call.path}`
    if (!(name in all)) throw new Error(`The test has no answer for ${name}`)
    calls.push(call)
    const handler = all[name]
    const answer: unknown = typeof handler === 'function' ? await handler(call) : handler
    if (answer instanceof Refusal) {
      return Response.json({ detail: answer.detail }, { status: answer.status })
    }
    if (answer instanceof Response) {
      // Like a real answer, it breaks off when the app stops listening.
      const { signal } = request
      return new Response(answer.body?.pipeThrough(new TransformStream(), { signal }), answer)
    }
    if (answer === undefined) return new Response(null, { status: 204 })
    return Response.json(answer)
  })

  const history = createMemoryHistory({ initialEntries: [address] })
  render(<App history={history} />)
  return {
    history,
    address: () => history.location.href,
    callsTo: (name: string) => calls.filter(({ method, path }) => `${method} ${path}` === name),
  }
}

/** An answer that comes in piece by piece, and what is still to come. */
export function answering() {
  const encoder = new TextEncoder()
  let to: ReadableStreamDefaultController<Uint8Array>
  const body = new ReadableStream<Uint8Array>({ start: (controller) => void (to = controller) })
  return {
    response: () => new Response(body, { headers: { 'content-type': 'text/event-stream' } }),
    send: (event: object) =>
      act(async () => {
        to.enqueue(encoder.encode(`data: ${JSON.stringify(event)}\n\n`))
        await new Promise((done) => setTimeout(done))
      }),
    end: () => act(() => to.close()),
  }
}
