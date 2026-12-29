import { useMutation } from '@tanstack/react-query'
import { deletePapers, type Paper } from 'api-client'
import { ask, messageOf } from '@/api'
import { countOf } from '@/library/papers'
import { Button } from '@/ui/Button'
import { Dialog, DialogButtons } from '@/ui/Dialog'
import { Problem } from '@/ui/Field'

type Props = { papers: Paper[]; onClose: () => void; onDeleted: () => void }

export function DeletePapersDialog({ papers, onClose, onDeleted }: Props) {
  const remove = useMutation({
    mutationFn: () => ask(deletePapers({ body: { paper_ids: papers.map(({ id }) => id) } })),
    onSuccess: ({ failed }) => {
      if (failed === 0) onDeleted()
    },
  })
  const failed = remove.data?.failed ?? 0

  if (failed > 0) {
    // Closing takes the selection away: some of it is gone already.
    return (
      <Dialog title="Not everything was deleted" onClose={onDeleted}>
        <p>
          {countOf(failed, 'paper')} couldn’t be deleted, because the place that keeps the
          file didn’t answer. Try again in a minute.
        </p>
        <DialogButtons>
          <Button look="solid" onClick={onDeleted}>
            Close
          </Button>
        </DialogButtons>
      </Dialog>
    )
  }
  return (
    <Dialog title={`Delete ${countOf(papers.length, 'paper')}?`} onClose={onClose}>
      <p>
        The PDF goes too, with its highlights, notes, chats and summary. This can’t be undone.
      </p>
      <ul className="max-h-40 list-disc overflow-y-auto pl-5">
        {papers.map(({ id, title }) => (
          <li key={id}>{title}</li>
        ))}
      </ul>
      {remove.isError && <Problem>{messageOf(remove.error)}</Problem>}
      <DialogButtons>
        <Button look="quiet" onClick={onClose}>
          Cancel
        </Button>
        <Button look="solid" disabled={remove.isPending} onClick={() => remove.mutate()}>
          {remove.isPending ? 'Deleting' : 'Delete'}
        </Button>
      </DialogButtons>
    </Dialog>
  )
}
