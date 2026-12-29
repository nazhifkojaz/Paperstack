import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createCollection, type Paper, setPaperCollections } from 'api-client'
import { type SubmitEvent, useState } from 'react'
import { ask, messageOf } from '@/api'
import { asTree } from '@/library/collections'
import { countOf, refreshPapers } from '@/library/papers'
import { libraryQuery } from '@/queries'
import { Button } from '@/ui/Button'
import { Dialog, DialogButtons } from '@/ui/Dialog'
import { Field, Problem } from '@/ui/Field'

/** Puts papers in collections, and takes them out. */
export function PaperCollectionsDialog({ papers, onClose }: { papers: Paper[]; onClose: () => void }) {
  const collections = useQuery(libraryQuery).data?.collections ?? []
  const queryClient = useQueryClient()
  // Only what someone clicked. The rest stays as it is.
  const [changes, setChanges] = useState<ReadonlyMap<string, boolean>>(new Map())
  const [newName, setNewName] = useState('')

  const holding = (id: string) => papers.filter((paper) => paper.collections.includes(id)).length

  const save = useMutation({
    mutationFn: async () => {
      const add_to = [...changes].filter(([, isIn]) => isIn).map(([id]) => id)
      if (newName.trim()) {
        const body = { name: newName.trim(), position: collections.length }
        const created = await ask(createCollection({ body }))
        add_to.push(created.id)
        // If the next step fails, a second try mustn't create it again.
        setNewName('')
        setChanges(new Map(changes).set(created.id, true))
      }
      await ask(
        setPaperCollections({
          body: {
            paper_ids: papers.map(({ id }) => id),
            add_to,
            remove_from: [...changes].filter(([, isIn]) => !isIn).map(([id]) => id),
          },
        }),
      )
    },
    onSuccess: onClose,
    onSettled: () => refreshPapers(queryClient),
  })

  function submit(event: SubmitEvent) {
    event.preventDefault()
    if (changes.size > 0 || newName.trim()) save.mutate()
    else onClose()
  }

  return (
    <Dialog title={`Collections of ${countOf(papers.length, 'paper')}`} onClose={onClose}>
      <form onSubmit={submit} className="flex flex-col gap-4">
        {collections.length > 0 && (
          <ul className="max-h-72 overflow-y-auto border-y border-rule py-1">
            {asTree(collections).map(({ id, name, depth }) => {
              const count = holding(id)
              const isIn = changes.get(id) ?? count === papers.length
              return (
                <li key={id} style={{ paddingLeft: `${Math.min(depth, 4)}rem` }}>
                  <label className="flex min-h-11 cursor-pointer items-center gap-3 rounded-card px-1 hover:bg-stock-raised">
                    <input
                      type="checkbox"
                      checked={isIn}
                      ref={(box) => {
                        if (box) {
                          box.indeterminate =
                            !changes.has(id) && count > 0 && count < papers.length
                        }
                      }}
                      onChange={() => setChanges(new Map(changes).set(id, !isIn))}
                      className="size-4.5 shrink-0 accent-stamp"
                    />
                    <span className="min-w-0 wrap-break-word">{name}</span>
                  </label>
                </li>
              )
            })}
          </ul>
        )}
        <Field
          label="New collection"
          value={newName}
          maxLength={255}
          onChange={(event) => setNewName(event.target.value)}
        />
        {save.isError && <Problem>{messageOf(save.error)}</Problem>}
        <DialogButtons>
          <Button look="quiet" onClick={onClose}>
            Cancel
          </Button>
          <Button look="solid" type="submit" disabled={save.isPending}>
            Save
          </Button>
        </DialogButtons>
      </form>
    </Dialog>
  )
}
