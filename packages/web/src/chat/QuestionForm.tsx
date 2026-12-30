import { type SubmitEvent, useEffect, useRef } from 'react'
import { type Chat, useChat } from '@/chat/Chat'
import { LONGEST_QUESTION, withQuote } from '@/chat/quote'
import { useModel } from '@/credits'
import { ChangeModel, ModelLine } from '@/settings/ModelLine'
import { Button } from '@/ui/Button'
import { CloseIcon } from '@/ui/icons'

/** Where a question is written. */
export function QuestionForm({ chat }: { chat: Chat }) {
  const { draft, quote } = useChat(chat, (state) => state)
  const isBusy = useChat(chat, ({ running }) => running !== null && !running.ended)
  const model = useModel('conversation')
  const ref = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {
    if (quote) ref.current?.focus()
  }, [quote])

  const prompt = chat.subject.kind === 'paper' ? 'Ask about this paper' : 'Ask these papers'
  const send = () => {
    const question = draft.trim()
    if (!question || isBusy) return
    chat.write({ draft: '', quote: null })
    void chat.ask({ content: withQuote(question, quote) })
  }

  if (model.isOut && !isBusy) {
    return (
      <p className="border-t border-rule px-5 py-4 text-[0.9375rem]">
        <strong className="font-semibold">You’ve used today’s credits.</strong> They refill at
        midnight UTC. Reading, highlighting and search still work.{' '}
        <ChangeModel kind="conversation" />
      </p>
    )
  }
  return (
    <form
      onSubmit={(event: SubmitEvent) => {
        event.preventDefault()
        send()
      }}
      className="flex flex-col gap-1.5 border-t border-rule px-5 pt-3 pb-4"
    >
      {quote && (
        <div className="flex items-start gap-2 bg-stock-raised py-1.5 pl-3">
          <p className="line-clamp-4 flex-1 font-serif text-[0.9375rem] leading-snug">
            {quote.text}
          </p>
          <button
            type="button"
            aria-label="Remove the quote"
            onClick={() => chat.write({ quote: null })}
            className="grid size-11 shrink-0 place-items-center"
          >
            <CloseIcon />
          </button>
        </div>
      )}
      <div className="flex items-end gap-2">
        <textarea
          ref={ref}
          aria-label={prompt}
          placeholder={prompt}
          rows={1}
          value={draft}
          maxLength={LONGEST_QUESTION}
          onChange={(event) => chat.write({ draft: event.target.value })}
          onKeyDown={(event) => {
            // While someone picks a character with an input method, Enter is theirs.
            if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
            event.preventDefault()
            send()
          }}
          className="field-sizing-content max-h-40 min-h-11 min-w-0 flex-1 resize-none border-b border-ink bg-transparent py-2.5 text-[0.9375rem] placeholder:text-soft"
        />
        {isBusy ? (
          <Button onClick={() => chat.stop()}>Stop</Button>
        ) : (
          <Button look="solid" type="submit" disabled={!draft.trim()}>
            Ask
          </Button>
        )}
      </div>
      <ModelLine kind="conversation" />
    </form>
  )
}
