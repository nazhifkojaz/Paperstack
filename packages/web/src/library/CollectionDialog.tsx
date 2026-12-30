import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  type CollectionInfo,
  createCollection,
  deleteCollection,
  orderCollections,
  updateCollection,
} from 'api-client'
import { type SubmitEvent, useId, useState } from 'react'
import { ask, messageOf } from '@/api'
import { asTree, withInner } from '@/library/collections'
import { libraryQuery } from '@/queries'
import { Button } from '@/ui/Button'
import { Dialog, DialogButtons } from '@/ui/Dialog'
import { Field, Problem } from '@/ui/Field'

type Props = {
  /** The one to change, or nothing for a new one. */
  collection?: CollectionInfo
  onClose: () => void
}

export function CollectionDialog({ collection, onClose }: Props) {
  const all = useQuery(libraryQuery).data?.collections ?? []
  const queryClient = useQueryClient()
  const [name, setName] = useState(collection?.name ?? '')
  const [parent, setParent] = useState(collection?.parent_id ?? '')
  const parentId = useId()
  const placeId = useId()

  /** What else is in there, in the order of the menu. */
  const besides = (parent: string) =>
    asTree(all).filter(
      (other) => (other.parent_id ?? '') === parent && other.id !== collection?.id,
    )
  // The one that it comes after, or nothing for the first place.
  const [after, setAfter] = useState(() => {
    const row = asTree(all).filter((other) => other.parent_id === collection?.parent_id)
    return row[row.findIndex(({ id }) => id === collection?.id) - 1]?.id ?? ''
  })
  const [placeBefore] = useState({ parent, after })

  const save = useMutation({
    mutationFn: async () => {
      const body = { name: name.trim(), parent_id: parent || null }
      if (collection) {
        await ask(updateCollection({ path: { collection_id: collection.id }, body }))
        if (parent !== placeBefore.parent || after !== placeBefore.after) {
          const ids = besides(parent).map(({ id }) => id)
          ids.splice(ids.indexOf(after) + 1, 0, collection.id)
          await ask(orderCollections({ body: { collection_ids: ids } }))
        }
      } else {
        await ask(createCollection({ body: { ...body, position: all.length } }))
      }
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: libraryQuery.queryKey })
      onClose()
    },
  })
  // It can't go inside itself.
  const own = collection ? withInner(all, collection.id) : []
  const places = asTree(all).filter(({ id }) => !own.includes(id))

  function submit(event: SubmitEvent) {
    event.preventDefault()
    if (name.trim()) save.mutate()
  }

  return (
    <Dialog title={collection ? 'Change collection' : 'New collection'} onClose={onClose}>
      <form onSubmit={submit} className="flex flex-col gap-4">
        <Field
          label="Name"
          value={name}
          maxLength={255}
          required
          autoFocus
          onChange={(event) => setName(event.target.value)}
        />
        {places.length > 0 && (
          <div className="flex flex-col gap-1">
            <label htmlFor={parentId} className="font-medium">
              Inside
            </label>
            <select
              id={parentId}
              value={parent}
              onChange={(event) => {
                setParent(event.target.value)
                setAfter(besides(event.target.value).at(-1)?.id ?? '')
              }}
              className="h-11 border-b border-soft bg-stock"
            >
              <option value="">No other collection</option>
              {places.map(({ id, name, depth }) => (
                <option key={id} value={id}>
                  {'\u2003'.repeat(depth) + name}
                </option>
              ))}
            </select>
          </div>
        )}
        {collection && besides(parent).length > 0 && (
          <div className="flex flex-col gap-1">
            <label htmlFor={placeId} className="font-medium">
              Place
            </label>
            <select
              id={placeId}
              value={after}
              onChange={(event) => setAfter(event.target.value)}
              className="h-11 border-b border-soft bg-stock"
            >
              <option value="">First</option>
              {besides(parent).map(({ id, name }) => (
                <option key={id} value={id}>
                  After {name}
                </option>
              ))}
            </select>
          </div>
        )}
        {save.isError && <Problem>{messageOf(save.error)}</Problem>}
        <DialogButtons>
          <Button look="quiet" onClick={onClose}>
            Cancel
          </Button>
          <Button look="solid" type="submit" disabled={save.isPending || !name.trim()}>
            {collection ? 'Save' : 'Create'}
          </Button>
        </DialogButtons>
      </form>
    </Dialog>
  )
}

type DeleteProps = {
  collection: CollectionInfo
  onClose: () => void
  onDeleted: () => void
}

export function DeleteCollectionDialog({ collection, onClose, onDeleted }: DeleteProps) {
  const all = useQuery(libraryQuery).data?.collections ?? []
  const queryClient = useQueryClient()
  const inner = withInner(all, collection.id).length - 1
  const remove = useMutation({
    mutationFn: () => ask(deleteCollection({ path: { collection_id: collection.id } })),
    onSuccess: async () => {
      onDeleted()
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: libraryQuery.queryKey }),
        queryClient.invalidateQueries({ queryKey: ['papers'] }),
      ])
    },
  })
  return (
    <Dialog title={`Delete “${collection.name}”?`} onClose={onClose}>
      <p>
        Its papers stay in your library
        {inner > 0 &&
          `, and so ${inner === 1 ? 'does the collection' : `do the ${inner} collections`} inside it`}
        . Its chats and insights are deleted.
      </p>
      {remove.isError && <Problem>{messageOf(remove.error)}</Problem>}
      <DialogButtons>
        <Button look="quiet" onClick={onClose}>
          Cancel
        </Button>
        <Button look="solid" disabled={remove.isPending} onClick={() => remove.mutate()}>
          Delete collection
        </Button>
      </DialogButtons>
    </Dialog>
  )
}
