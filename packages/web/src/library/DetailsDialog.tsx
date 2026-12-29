import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  getPaperDetails,
  lookUpPaperDetails,
  type Paper,
  type PaperDetails,
  savePaperDetails,
} from 'api-client'
import { type SubmitEvent, useState } from 'react'
import { ask, messageOf } from '@/api'
import { refreshPapers } from '@/library/papers'
import { Button } from '@/ui/Button'
import { Dialog, DialogButtons } from '@/ui/Dialog'
import { Field, Problem } from '@/ui/Field'

type Props = { paper: Paper; onClose: () => void }

export function DetailsDialog({ paper, onClose }: Props) {
  const details = useQuery({
    queryKey: ['details', paper.id],
    queryFn: ({ signal }) => ask(getPaperDetails({ signal, path: { paper_id: paper.id } })),
    // What someone types must not be replaced by an answer that comes in later.
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    gcTime: 0,
  })
  return (
    <Dialog title="Edit details" onClose={onClose}>
      {details.data && <DetailsForm paper={paper} saved={details.data} onClose={onClose} />}
      {details.isPending && <p role="status">Loading</p>}
      {details.isError && <Problem>{messageOf(details.error)}</Problem>}
    </Dialog>
  )
}

type Typed = Record<'title' | 'authors' | 'year' | 'doi', string>

function asTyped({ title, authors, year, doi }: PaperDetails): Typed {
  return { title, authors: authors ?? '', year: year?.toString() ?? '', doi: doi ?? '' }
}

function DetailsForm({ paper, saved, onClose }: Props & { saved: PaperDetails }) {
  const queryClient = useQueryClient()
  const [typed, setTyped] = useState(() => asTyped(saved))
  const path = { paper_id: paper.id }

  const lookUp = useMutation({
    mutationFn: () => ask(lookUpPaperDetails({ path, body: { identifier: typed.doi.trim() } })),
    onSuccess: (found) => {
      setTyped(asTyped(found))
      void refreshPapers(queryClient)
    },
  })
  const save = useMutation({
    mutationFn: () => {
      const body = {
        title: typed.title.trim(),
        authors: typed.authors.trim() || null,
        year: typed.year ? Number(typed.year) : null,
        doi: typed.doi.trim() || null,
      }
      return ask(savePaperDetails({ path, body }))
    },
    onSuccess: () => {
      void refreshPapers(queryClient)
      onClose()
    },
  })

  const field = (name: keyof Typed) => ({
    value: typed[name],
    onChange: (event: { target: { value: string } }) =>
      setTyped({ ...typed, [name]: event.target.value }),
  })

  function submit(event: SubmitEvent) {
    event.preventDefault()
    if (typed.title.trim()) save.mutate()
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-2">
      <Field label="Title" required maxLength={500} autoFocus {...field('title')} />
      <Field
        label="Authors"
        note="With commas between them: Patrick Lewis, Ethan Perez"
        maxLength={20000}
        {...field('authors')}
      />
      <Field
        label="Year"
        type="number"
        min={1000}
        max={2100}
        className="font-mono"
        {...field('year')}
      />
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <Field
            label="DOI"
            maxLength={255}
            spellCheck={false}
            className="font-mono"
            note={lookUp.isSuccess && 'Filled in and saved.'}
            {...field('doi')}
          />
        </div>
        <Button
          className="mt-6"
          disabled={lookUp.isPending || !typed.doi.trim()}
          onClick={() => lookUp.mutate()}
        >
          Fill in from DOI
        </Button>
      </div>
      {lookUp.isError && <Problem>{messageOf(lookUp.error)}</Problem>}
      {save.isError && <Problem>{messageOf(save.error)}</Problem>}
      <DialogButtons>
        <Button look="quiet" onClick={onClose}>
          Cancel
        </Button>
        <Button look="solid" type="submit" disabled={save.isPending || !typed.title.trim()}>
          Save
        </Button>
      </DialogButtons>
    </form>
  )
}
