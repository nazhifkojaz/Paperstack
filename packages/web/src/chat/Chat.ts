import { type QueryClient, queryOptions } from '@tanstack/react-query'
import {
  askAboutPassage,
  type ConversationResponse,
  createConversation,
  getMessages,
  listConversations,
  type MessageResponse,
  type PassageQuestion,
  streamMessage,
} from 'api-client'
import { useSyncExternalStore } from 'react'
import { ApiError, ask, messageOf } from '@/api'
import { type AnswerEvent, readEvents, type Step } from '@/chat/events'
import type { Quote } from '@/chat/quote'
import { creditsQuery } from '@/queries'

/** What a chat is about. */
export type Subject = { kind: 'paper' | 'collection'; id: string }

const asKeys = ({ kind, id }: Subject) =>
  kind === 'paper' ? { pdf_id: id } : { collection_id: id }

export const conversationsQuery = (subject: Subject) =>
  queryOptions({
    queryKey: ['conversations', subject.id],
    // Not cancelled when the panel closes: a question may be waiting for it.
    queryFn: () => ask(listConversations({ query: asKeys(subject) })),
  })

export const messagesQuery = (conversationId: string) =>
  queryOptions({
    queryKey: ['messages', conversationId],
    queryFn: ({ signal }) =>
      ask(getMessages({ signal, path: { conversation_id: conversationId } })),
  })

/** `content` is the question as the chat keeps it. A passage is explained or
 *  paraphrased instead, by a shorter way. */
export type Question = { content: string; passage?: PassageQuestion }

/** The answer that is being written, or that stopped before it was finished. */
export type Running = {
  /** Null until it is known, which it isn't yet if that is what went wrong. */
  conversation: string | null
  question: Question
  steps: Step[]
  words: string
  /** Set when it won't go on. */
  ended?: { problem: string | null }
}

type State = {
  /** The conversation that is open: null for a new one, undefined for the latest. */
  open: string | null | undefined
  draft: string
  quote: Quote | null
  running: Running | null
}

const CUT_OFF = 'The answer stopped halfway. Try again.'

/** The chat about a paper or a collection. It goes on while its panel is closed. */
export class Chat {
  readonly subject: Subject
  state: State = { open: undefined, draft: '', quote: null, running: null }

  readonly #queries: QueryClient
  readonly #listeners = new Set<() => void>()
  #stopping = new AbortController()

  constructor(subject: Subject, queries: QueryClient) {
    this.subject = subject
    this.#queries = queries
  }

  subscribe = (listener: () => void) => {
    this.#listeners.add(listener)
    return () => this.#listeners.delete(listener)
  }

  open(conversation: State['open']) {
    this.#set({ open: conversation, running: this.isBusy ? this.state.running : null })
  }

  write(change: Partial<Pick<State, 'draft' | 'quote'>>) {
    this.#set(change)
  }

  stop() {
    this.#stopping.abort()
  }

  get isBusy() {
    return this.state.running !== null && !this.state.running.ended
  }

  async ask(question: Question) {
    if (this.isBusy) return
    this.#stopping = new AbortController()
    const { signal } = this.#stopping
    const running: Running = { conversation: null, question, steps: [], words: '' }
    this.#set({ running })
    let conversation: string | null = null
    try {
      conversation = await this.#conversation()
      this.#go({ conversation })
      const path = { conversation_id: conversation }
      const how = { path, signal, parseAs: 'stream' } as const
      const answer = question.passage
        ? askAboutPassage({ ...how, body: question.passage })
        : streamMessage({ ...how, body: { content: question.content } })
      await this.#read((await ask(answer)) as ReadableStream<Uint8Array>, conversation)
    } catch (error) {
      this.#go({ ended: { problem: signal.aborted ? null : messageOf(error) } })
    }
    void this.#refresh(conversation, question)
  }

  async #conversation(): Promise<string> {
    if (this.state.open) return this.state.open
    const { queryKey } = conversationsQuery(this.subject)
    if (this.state.open === undefined) {
      const [latest] = await this.#queries.query(conversationsQuery(this.subject))
      if (latest) return latest.id
    }
    const made = await ask(createConversation({ body: asKeys(this.subject) }))
    this.#queries.setQueryData<ConversationResponse[]>(queryKey, (all = []) => [made, ...all])
    this.#queries.setQueryData<MessageResponse[]>(messagesQuery(made.id).queryKey, [])
    this.#set({ open: made.id })
    return made.id
  }

  async #read(body: ReadableStream<Uint8Array>, conversation: string) {
    for await (const event of readEvents(body)) {
      const { running } = this.state
      if (!running) return
      if (event.type === 'step') this.#go({ steps: [...running.steps, event.step] })
      if (event.type === 'token') this.#go({ words: running.words + event.token })
      if (event.type === 'error') throw new ApiError(null, event.error)
      if (event.type === 'done') return this.#finish(event, running, conversation)
    }
    throw new ApiError(null, CUT_OFF)
  }

  #finish(
    { message_id, agent_steps, context_chunks }: Extract<AnswerEvent, { type: 'done' }>,
    { question, words }: Running,
    conversation: string,
  ) {
    const created_at = new Date().toISOString()
    const { queryKey } = messagesQuery(conversation)
    this.#queries.setQueryData<MessageResponse[]>(queryKey, (before = []) => [
      ...before.filter((_, index) => !isRepeated(before, index, question.content)),
      { id: crypto.randomUUID(), role: 'user', content: question.content, created_at },
      {
        id: message_id,
        role: 'assistant',
        content: words,
        agent_steps,
        context_chunks,
        created_at,
      },
    ])
    this.#set({ running: null })
  }

  async #refresh(conversation: string | null, { passage }: Question) {
    const { queryKey } = conversationsQuery(this.subject)
    const changed = [
      queryKey,
      creditsQuery.queryKey,
      ...(conversation ? [messagesQuery(conversation).queryKey] : []),
      ...(passage?.highlight_id ? [['highlights', this.subject.id]] : []),
    ]
    await Promise.all(changed.map((queryKey) => this.#queries.invalidateQueries({ queryKey })))
  }

  #go(change: Partial<Running>) {
    if (this.state.running) this.#set({ running: { ...this.state.running, ...change } })
  }

  #set(change: Partial<State>) {
    this.state = { ...this.state, ...change }
    this.#listeners.forEach((listener) => {
      listener()
    })
  }
}

/** Whether a question was asked again right away, because it wasn't answered. Give
 *  the question that is being answered now for the last message. */
export function isRepeated(
  messages: MessageResponse[],
  index: number,
  asking?: string,
): boolean {
  const message = messages[index]
  const next = messages[index + 1]
  if (message?.role !== 'user') return false
  if (!next) return message.content === asking
  return next.role === 'user' && next.content === message.content
}

export function useChat<T>(chat: Chat, pick: (state: State) => T): T {
  return useSyncExternalStore(chat.subscribe, () => pick(chat.state))
}
