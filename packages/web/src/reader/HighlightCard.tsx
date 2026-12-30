import type { Highlight, HighlightChange, HighlightColor, HighlightSet } from 'api-client'
import { useEffect, useEffectEvent, useId, useRef, useState } from 'react'
import { Answer } from '@/chat/Answer'
import type { Citation } from '@/chat/citations'
import { isSaved } from '@/reader/highlights'
import type { Task } from '@/reader/passage'
import { PassageActions } from '@/reader/PassageActions'
import { ColorButton, Swatch } from '@/reader/Toolbar'
import { Button } from '@/ui/Button'
import { focusNeighbour } from '@/ui/focus'

type Props = {
  highlight: Highlight
  isLost: boolean
  isChosen: boolean
  colors: HighlightColor[]
  sets: HighlightSet[]
  onChoose: () => void
  /** Closes the notes, where they cover the paper. */
  onShow: () => void
  onChange: (change: HighlightChange) => void
  onDelete: () => void
  onAsk: (how: Task | 'ask') => void
  onCite: (citation: Citation) => void
}

/** One highlight in the notes. The chosen one opens up, to write a note or change
 *  its colour. */
export function HighlightCard(props: Props) {
  const { highlight, isLost, isChosen, onChoose, onDelete, ...edit } = props
  const { color, text, note, kind } = highlight
  const ref = useRef<HTMLLIElement>(null)

  useEffect(() => {
    if (isChosen) ref.current?.scrollIntoView({ block: 'nearest' })
  }, [isChosen])

  return (
    <li ref={ref} data-highlight className="border-b border-rule">
      <button
        type="button"
        aria-expanded={isChosen}
        onClick={onChoose}
        className="-mx-2 grid w-[calc(100%+1rem)] grid-cols-[0.875rem_1fr] gap-x-3 gap-y-1 px-2 pt-2.5 pb-3 text-left hover:bg-stock-raised"
      >
        <Swatch color={color} className="mt-1 size-3.5" />
        <span className="font-serif text-base leading-snug wrap-break-word">
          {text ?? (kind === 'pin' ? 'A note on this page' : 'A box on this page')}
        </span>
        {isLost && <span className="col-start-2 text-soft">Not found on the page.</span>}
        {note && !isChosen && (
          <span className="col-start-2 wrap-break-word whitespace-pre-line">{note}</span>
        )}
      </button>
      {isChosen && (
        <Details
          key={highlight.id}
          highlight={highlight}
          onDelete={() => {
            focusNeighbour(ref.current, '[data-highlight] > button')
            onDelete()
          }}
          {...edit}
        />
      )}
    </li>
  )
}

type DetailsProps = Omit<Props, 'isLost' | 'isChosen' | 'onChoose'>

function Details({ highlight, colors, sets, onShow, ...actions }: DetailsProps) {
  const { onChange, onDelete, onAsk, onCite } = actions
  const [isDeleting, setIsDeleting] = useState(false)
  const { color, note, explanation, paraphrase, set_id } = highlight
  const canEdit = isSaved(highlight)
  const setField = useId()

  return (
    <div className="flex flex-col gap-3 pt-1 pb-4">
      <div role="group" aria-label="Colour" className="flex">
        {colors.map((other) => (
          <ColorButton
            key={other.color}
            color={other.color}
            label={other.label}
            isChosen={other.color === color}
            onClick={() => onChange({ color: other.color })}
          />
        ))}
      </div>
      <Note note={note} onSave={(note) => onChange({ note })} />
      {highlight.text && <PassageActions onAsk={onAsk} />}
      <Written title="Explanation" text={explanation} onCite={onCite} />
      <Written title="Paraphrase" text={paraphrase} onCite={onCite} />
      <div className="flex flex-wrap items-center justify-between gap-2">
        {highlight.boxes.length > 0 && (
          <Button look="link" className="lg:hidden" onClick={onShow}>
            Show in the paper
          </Button>
        )}
        {sets.length > 1 && (
          <span className="flex min-w-0 items-center gap-2">
            <label htmlFor={setField}>In</label>
            <select
              id={setField}
              value={set_id}
              disabled={!canEdit}
              onChange={(event) => onChange({ set_id: event.target.value })}
              className="h-11 max-w-44 min-w-0 border-b border-soft bg-stock"
            >
              {sets.map(({ id, name }) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
            </select>
          </span>
        )}
        {isDeleting ? (
          <span
            role="group"
            aria-label="Delete this highlight and its note?"
            className="flex items-center gap-2"
          >
            <span>With its note?</span>
            <Button look="solid" onClick={onDelete}>
              Delete
            </Button>
            <Button look="quiet" autoFocus onClick={() => setIsDeleting(false)}>
              Keep
            </Button>
          </span>
        ) : (
          <Button
            look="link"
            disabled={!canEdit}
            onClick={() =>
              note || explanation || paraphrase ? setIsDeleting(true) : onDelete()
            }
          >
            Delete
          </Button>
        )}
      </div>
    </div>
  )
}

const PAUSE_MS = 1000

/** Saves by itself: after a pause in typing, and when the card or the page closes. */
function Note({ note, onSave }: { note: string | null; onSave: (note: string) => void }) {
  const [text, setText] = useState(note ?? '')
  const saved = useRef(note)

  const save = () => {
    if (text.trim() === (saved.current ?? '').trim()) return
    saved.current = text
    onSave(text)
  }
  const saveLatest = useEffectEvent(save)
  // If saving failed, this is the old note again, and leaving the field tries again.
  useEffect(() => {
    saved.current = note
  }, [note])
  useEffect(() => {
    const timer = setTimeout(() => saveLatest(), PAUSE_MS)
    return () => clearTimeout(timer)
  }, [text])
  useEffect(() => {
    const saveNow = () => saveLatest()
    window.addEventListener('pagehide', saveNow)
    return () => {
      window.removeEventListener('pagehide', saveNow)
      saveNow()
    }
  }, [])

  return (
    <textarea
      aria-label="Note"
      placeholder="Write a note"
      value={text}
      maxLength={50_000}
      onChange={(event) => setText(event.target.value)}
      onBlur={save}
      className="field-sizing-content min-h-20 w-full resize-y border border-soft bg-transparent p-2 placeholder:text-soft"
    />
  )
}

type WrittenProps = { title: string; text: string | null; onCite: Props['onCite'] }

/** What the assistant wrote about this highlight. */
function Written({ title, text, onCite }: WrittenProps) {
  if (!text) return null
  return (
    <details>
      <summary className="flex min-h-11 items-center font-medium underline underline-offset-3">
        {title}
      </summary>
      <Answer text={text} onCite={onCite} />
    </details>
  )
}
