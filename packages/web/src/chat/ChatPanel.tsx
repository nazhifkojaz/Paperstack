import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { deleteConversation, type MessageResponse, type Paper } from 'api-client'
import { Fragment, type ReactNode, useEffect, useMemo, useRef, useState } from 'react'
import { ask, messageOf } from '@/api'
import { Answer } from '@/chat/Answer'
import {
  type Chat,
  conversationsQuery,
  isRepeated,
  messagesQuery,
  type Running,
  useChat,
} from '@/chat/Chat'
import type { Citation } from '@/chat/citations'
import type { Step } from '@/chat/events'
import { paperFinder } from '@/chat/names'
import { QuestionForm } from '@/chat/QuestionForm'
import { splitQuote } from '@/chat/quote'
import { currentStep, describeSteps } from '@/chat/steps'
import { useModel } from '@/credits'
import { Button } from '@/ui/Button'
import { Problem } from '@/ui/Field'
import { PlusIcon } from '@/ui/icons'

type Props = {
  chat: Chat
  /** Shows a cited place in the paper that is open. */
  onCite?: ((citation: Citation) => void) | undefined
  /** The papers that a chat about a collection can cite. */
  papers?: Paper[] | undefined
}

export function ChatPanel({ chat, onCite, papers }: Props) {
  const conversations = useQuery(conversationsQuery(chat.subject))
  const opened = useChat(chat, ({ open }) => open)
  const open = opened === undefined ? conversations.data?.[0]?.id : opened
  return (
    <>
      {conversations.data && conversations.data.length > 0 && (
        <Conversations chat={chat} open={open} />
      )}
      {conversations.isError ? (
        <div className="flex-1 p-5">
          <Problem>{messageOf(conversations.error)}</Problem>
        </div>
      ) : (
        <Thread
          key={open ?? 'new'}
          chat={chat}
          conversation={open ?? null}
          onCite={onCite}
          papers={papers}
        />
      )}
      <QuestionForm chat={chat} />
    </>
  )
}

type ConversationsProps = { chat: Chat; open: string | null | undefined }

function Conversations({ chat, open }: ConversationsProps) {
  const { queryKey } = conversationsQuery(chat.subject)
  const { data: all = [] } = useQuery(conversationsQuery(chat.subject))
  const queryClient = useQueryClient()
  const [isDeleting, setIsDeleting] = useState(false)
  const remove = useMutation({
    mutationFn: (id: string) =>
      ask(deleteConversation({ path: { conversation_id: id } })).then(() => id),
    onSuccess: (id) => {
      queryClient.setQueryData(queryKey, (all) => all?.filter((other) => other.id !== id))
      chat.open(undefined)
      setIsDeleting(false)
    },
  })
  const isBusy = useChat(chat, ({ running }) => running !== null && !running.ended)

  if (isDeleting && open) {
    return (
      <div
        role="group"
        aria-label="Delete this chat?"
        className="flex min-h-14 flex-wrap items-center gap-2 border-b border-rule px-5"
      >
        <span className="mr-auto">Delete this chat?</span>
        <Button look="solid" disabled={remove.isPending} onClick={() => remove.mutate(open)}>
          Delete
        </Button>
        <Button look="quiet" autoFocus onClick={() => setIsDeleting(false)}>
          Keep
        </Button>
        {remove.isError && <Problem>{messageOf(remove.error)}</Problem>}
      </div>
    )
  }
  return (
    <div className="flex min-h-14 items-center gap-1 border-b border-rule px-5">
      <select
        aria-label="Chat"
        value={open ?? ''}
        disabled={isBusy}
        onChange={(event) => chat.open(event.target.value || null)}
        className="h-11 min-w-0 flex-1 bg-stock font-medium text-ellipsis"
      >
        {!open && <option value="">New chat</option>}
        {all.map(({ id, title }) => (
          <option key={id} value={id}>
            {title?.replace(/\s*\n+>?\s*/g, ' ') ?? 'New chat'}
          </option>
        ))}
      </select>
      {open && (
        <>
          <Button look="quiet" disabled={isBusy} onClick={() => chat.open(null)}>
            <PlusIcon />
            New
          </Button>
          <Button look="quiet" disabled={isBusy} onClick={() => setIsDeleting(true)}>
            Delete
          </Button>
        </>
      )}
    </div>
  )
}

type ThreadProps = Props & { conversation: string | null }

function Thread({ chat, conversation, onCite, papers }: ThreadProps) {
  const messages = useQuery({
    ...messagesQuery(conversation ?? 'new'),
    enabled: conversation !== null,
  })
  const running = useChat(chat, ({ running }) =>
    (running?.conversation ?? conversation) === conversation ? running : null,
  )
  const isBusy = running !== null && !running.ended
  const ref = useRef<HTMLDivElement>(null)
  useFollowing(
    ref,
    `${messages.data?.length} ${running?.words.length} ${running?.steps.length}`,
  )

  const shown = (messages.data ?? []).filter(
    (_, index, all) => !isRepeated(all, index, running?.question.content),
  )
  return (
    <div
      ref={ref}
      tabIndex={0}
      role="region"
      aria-label="Chat"
      className="flex flex-1 flex-col gap-5 overflow-y-auto px-5 pt-5 pb-4 outline-offset-[-2px]"
    >
      {messages.isLoading && <p role="status">Getting the chat</p>}
      {messages.isError && <Problem>{messageOf(messages.error)}</Problem>}
      {shown.length === 0 && !running && !messages.isLoading && !messages.isError && (
        <Suggestions chat={chat} />
      )}
      {shown.map((message, index) => (
        <Fragment key={message.id}>
          <Message message={message} onCite={onCite} papers={papers} />
          {message.role === 'user' && shown[index + 1]?.role !== 'assistant' && (
            <Unfinished
              text="This wasn’t answered."
              onAgain={isBusy ? undefined : () => void chat.ask({ content: message.content })}
            />
          )}
        </Fragment>
      ))}
      {running && <Answering chat={chat} running={running} onCite={onCite} papers={papers} />}
    </div>
  )
}

/** Keeps the end of the chat on the screen, unless someone scrolled up to read. */
function useFollowing(ref: React.RefObject<HTMLDivElement | null>, content: string) {
  const isAtEnd = useRef(true)
  useEffect(() => {
    const box = ref.current
    if (!box) return
    const onScroll = () => {
      isAtEnd.current = box.scrollHeight - box.scrollTop - box.clientHeight < 60
    }
    box.addEventListener('scroll', onScroll, { passive: true })
    return () => box.removeEventListener('scroll', onScroll)
  }, [ref])
  useEffect(() => {
    if (ref.current && isAtEnd.current) ref.current.scrollTop = ref.current.scrollHeight
  }, [ref, content])
}

const SUGGESTIONS = {
  paper: {
    title: 'Ask this paper anything',
    questions: [
      'What is new in this paper?',
      'How did they test it?',
      'What are the limitations?',
    ],
  },
  collection: {
    title: 'Ask these papers anything',
    questions: [
      'What do these papers agree on?',
      'Which methods do they compare?',
      'Where do their results differ?',
    ],
  },
}

function Suggestions({ chat }: { chat: Chat }) {
  const { title, questions } = SUGGESTIONS[chat.subject.kind]
  const { isOut } = useModel('conversation')
  return (
    <div className="mt-auto flex flex-col gap-2">
      <h2 className="mb-1 font-serif text-2xl leading-tight font-medium">{title}</h2>
      {(isOut ? [] : questions).map((question) => (
        <button
          key={question}
          type="button"
          onClick={() => void chat.ask({ content: question })}
          className="min-h-11 rounded-card border border-soft px-3.5 py-2 text-left hover:bg-stock-raised"
        >
          {question}
        </button>
      ))}
    </div>
  )
}

type MessageProps = Omit<Props, 'chat'> & { message: MessageResponse }

function Message({ message, onCite, papers }: MessageProps) {
  const { role, content, agent_steps, context_chunks: sources } = message
  const find = useFinder(papers, sources)
  if (role === 'user') return <Asked content={content} />
  return (
    <div className="-mt-3 flex flex-col gap-2">
      <Steps steps={(agent_steps ?? []) as Step[]} />
      <Answer text={content} onCite={onCite} find={find} />
      <CopyButton text={content} />
    </div>
  )
}

/** Finds the papers that an answer about a collection names. */
function useFinder(papers: Props['papers'], sources: MessageResponse['context_chunks']) {
  return useMemo(
    () => papers && paperFinder(papers, new Set(sources?.map(({ pdf_id }) => pdf_id ?? ''))),
    [papers, sources],
  )
}

function Asked({ content }: { content: string }) {
  const { question, quote } = splitQuote(content)
  return (
    <div className="flex flex-col gap-2">
      {quote && (
        <blockquote className="line-clamp-6 bg-stock-raised px-3 py-2 font-serif text-[0.9375rem] leading-snug wrap-break-word">
          {quote}
        </blockquote>
      )}
      <h2 className="text-[0.9375rem] leading-snug font-semibold wrap-break-word whitespace-pre-line">
        {question}
      </h2>
    </div>
  )
}

function Steps({ steps }: { steps: Step[] }) {
  const { summary, lines } = describeSteps(steps)
  if (!summary) return null
  return (
    <details className="text-[0.8125rem] text-soft">
      <summary className="min-h-6">{summary}</summary>
      <ol className="flex flex-col gap-0.5 py-1 pl-3.5">
        {lines.map((line, index) => (
          <li key={index} className="wrap-break-word">
            {line}
          </li>
        ))}
      </ol>
    </details>
  )
}

function CopyButton({ text }: { text: string }) {
  const [isCopied, setIsCopied] = useState(false)
  return (
    <Button
      look="link"
      className="self-start text-[0.8125rem]"
      onClick={() => {
        void navigator.clipboard.writeText(text).then(() => setIsCopied(true))
      }}
    >
      {isCopied ? 'Copied' : 'Copy'}
    </Button>
  )
}

type AnsweringProps = Props & { running: Running }

function Answering({ chat, running, onCite, papers }: AnsweringProps) {
  const find = useFinder(papers, null)
  const { question, steps, words, ended } = running
  return (
    <>
      <Asked content={question.content} />
      <div className="-mt-3 flex flex-col gap-2">
        {words && <Steps steps={steps} />}
        <p role="status" className={words ? 'sr-only' : 'text-soft'}>
          {!ended && (words ? 'Writing the answer' : currentStep(steps))}
        </p>
        {!ended && !words && <span aria-hidden className="working-bar w-24" />}
        {words && <Answer text={words} onCite={onCite} find={find} />}
      </div>
      {ended && (
        <Unfinished
          text={ended.problem ?? (words ? 'Stopped. This much isn’t saved.' : 'Stopped.')}
          isProblem={ended.problem !== null}
          onAgain={() => void chat.ask(question)}
        />
      )}
    </>
  )
}

type UnfinishedProps = {
  text: ReactNode
  isProblem?: boolean
  onAgain: (() => void) | undefined
}

function Unfinished({ text, isProblem, onAgain }: UnfinishedProps) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-3">
      {isProblem ? <Problem>{text}</Problem> : <p className="text-soft">{text}</p>}
      {onAgain && (
        <Button look="link" onClick={onAgain}>
          Ask again
        </Button>
      )}
    </div>
  )
}
