import type { HighlightList, HighlightSet } from 'api-client'
import { type SubmitEvent, useId, useState } from 'react'
import { messageOf } from '@/api'
import { countOf } from '@/library/papers'
import { type SetChange, useChangeSet } from '@/reader/highlights'
import { Button } from '@/ui/Button'
import { Dialog, DialogButtons } from '@/ui/Dialog'
import { Field, Problem } from '@/ui/Field'

type Props = {
  paperId: string
  list: HighlightList
  hiddenSets: ReadonlySet<string>
  onHiddenSets: (sets: ReadonlySet<string>) => void
  /** Where new highlights go. */
  target: string | undefined
  onTarget: (set: string) => void
}

export function HighlightSets({
  paperId,
  list,
  hiddenSets,
  onHiddenSets,
  target,
  onTarget,
}: Props) {
  const [editing, setEditing] = useState<HighlightSet | 'new' | null>(null)
  const targetField = useId()
  const own = list.sets.filter(({ is_auto }) => !is_auto)
  const countIn = (id: string) => list.highlights.filter(({ set_id }) => set_id === id).length

  const toggle = (id: string) => {
    const hidden = new Set(hiddenSets)
    if (!hidden.delete(id)) hidden.add(id)
    onHiddenSets(hidden)
  }
  if (list.sets.length === 0) return null
  return (
    <section aria-label="Sets">
      <ul className="border-t border-rule">
        {list.sets.map((set) => (
          <li key={set.id} className="flex min-h-11 items-center border-b border-rule">
            <label className="flex min-h-11 min-w-0 flex-1 items-center gap-2.5">
              <input
                type="checkbox"
                checked={!hiddenSets.has(set.id)}
                onChange={() => toggle(set.id)}
                className="size-4.5 shrink-0 accent-stamp"
              />
              <span className="min-w-0 flex-1 wrap-break-word">{set.name}</span>
              <span className="font-mono text-[0.9375rem]">{countIn(set.id)}</span>
            </label>
            <button
              type="button"
              aria-label={`Edit ${set.name}`}
              onClick={() => setEditing(set)}
              className="ml-2 min-h-11 px-2 underline underline-offset-3 hover:no-underline"
            >
              Edit
            </button>
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap items-center justify-between gap-x-4">
        <Button look="link" onClick={() => setEditing('new')}>
          New set
        </Button>
        {own.length > 1 && (
          <span className="flex min-w-0 items-center gap-2">
            <label htmlFor={targetField}>New highlights go to</label>
            <select
              id={targetField}
              value={target}
              onChange={(event) => onTarget(event.target.value)}
              className="h-11 max-w-36 min-w-0 border-b border-soft bg-stock"
            >
              {own.map(({ id, name }) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
            </select>
          </span>
        )}
      </div>
      {editing && (
        <SetDialog
          paperId={paperId}
          set={editing === 'new' ? null : editing}
          count={editing === 'new' ? 0 : countIn(editing.id)}
          onClose={() => setEditing(null)}
        />
      )}
    </section>
  )
}

type SetDialogProps = {
  paperId: string
  set: HighlightSet | null
  count: number
  onClose: () => void
}

function SetDialog({ paperId, set, count, onClose }: SetDialogProps) {
  const [name, setName] = useState(set?.name ?? '')
  const [isDeleting, setIsDeleting] = useState(false)
  const { mutate, isPending, isError, error } = useChangeSet(paperId)
  const change = (what: SetChange) => mutate(what, { onSuccess: onClose })

  const save = (event: SubmitEvent) => {
    event.preventDefault()
    const wanted = name.trim()
    if (wanted) change({ ...(set && { id: set.id }), name: wanted })
  }
  if (set && isDeleting) {
    return (
      <Dialog title={`Delete ${set.name}?`} onClose={onClose}>
        <p>
          {count > 0
            ? `Its ${countOf(count, 'highlight')} and their notes go too. This can’t be undone.`
            : 'There are no highlights in it.'}
        </p>
        {isError && <Problem>{messageOf(error)}</Problem>}
        <DialogButtons>
          <Button autoFocus onClick={() => setIsDeleting(false)}>
            Keep it
          </Button>
          <Button look="solid" disabled={isPending} onClick={() => change({ id: set.id })}>
            Delete
          </Button>
        </DialogButtons>
      </Dialog>
    )
  }
  return (
    <Dialog title={set ? 'Change set' : 'New set'} onClose={onClose}>
      <form onSubmit={save} className="flex flex-col gap-4">
        <Field
          label="Name"
          value={name}
          maxLength={255}
          autoFocus
          onChange={(event) => setName(event.target.value)}
        />
        {isError && <Problem>{messageOf(error)}</Problem>}
        <DialogButtons>
          {set && (
            <Button look="quiet" className="mr-auto" onClick={() => setIsDeleting(true)}>
              Delete the set
            </Button>
          )}
          <Button look="solid" type="submit" disabled={isPending || !name.trim()}>
            {set ? 'Save' : 'Make the set'}
          </Button>
        </DialogButtons>
      </form>
    </Dialog>
  )
}
