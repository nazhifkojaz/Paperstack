import { useMutation, useQueryClient } from '@tanstack/react-query'
import { exportPapers, type Paper } from 'api-client'
import { type ReactNode, useState } from 'react'
import { ask, messageOf } from '@/api'
import { DeletePapersDialog } from '@/library/DeletePapersDialog'
import { DetailsDialog } from '@/library/DetailsDialog'
import { PaperCollectionsDialog } from '@/library/PaperCollectionsDialog'
import { countOf, refreshPapers } from '@/library/papers'
import type { Selection } from '@/library/selection'
import { Button } from '@/ui/Button'

type Props = {
  selection: Selection
  /** The papers on the page now, which may have changed since they were picked. */
  shown: Paper[]
}

export function SelectionBar({ selection, shown }: Props) {
  const queryClient = useQueryClient()
  const [open, setOpen] = useState<'collections' | 'details' | 'delete' | null>(null)
  const papers = selection.papers.map((paper) => shown.find(({ id }) => id === paper.id) ?? paper)
  const ids = papers.map(({ id }) => id)

  const bibtex = useMutation({
    mutationFn: () => ask(exportPapers({ body: { paper_ids: ids } })),
    onSuccess: ({ bibtex }) => saveAs('papers.bib', bibtex),
  })

  const [first] = papers
  if (!first) return null

  const close = () => setOpen(null)
  return (
    <>
      <section
        aria-label="Selected papers"
        className="focus-on-dark fixed bottom-6 left-1/2 z-10 flex w-max max-w-[calc(100%-2rem)] -translate-x-1/2 flex-wrap items-center gap-1 rounded-card bg-ink py-1.5 pr-1.5 pl-5 text-stock shadow-[0_12px_28px_-10px_rgb(10_13_16/0.7)]"
      >
        <span role="status" className="mr-3 font-mono">
          {bibtex.isError ? messageOf(bibtex.error) : countOf(papers.length, 'paper')}
        </span>
        <Button look="solid" onClick={() => setOpen('collections')}>
          Add to collection
        </Button>
        {papers.length === 1 && (
          <BarButton onClick={() => setOpen('details')}>Edit details</BarButton>
        )}
        <BarButton disabled={bibtex.isPending} onClick={() => bibtex.mutate()}>
          Export BibTeX
        </BarButton>
        <BarButton onClick={() => setOpen('delete')}>Delete</BarButton>
        <BarButton onClick={selection.clear}>Clear</BarButton>
      </section>
      {open === 'collections' && <PaperCollectionsDialog papers={papers} onClose={close} />}
      {open === 'details' && <DetailsDialog paper={first} onClose={close} />}
      {open === 'delete' && (
        <DeletePapersDialog
          papers={papers}
          onClose={close}
          onDeleted={() => {
            selection.clear()
            void refreshPapers(queryClient)
          }}
        />
      )}
    </>
  )
}

type BarButtonProps = { disabled?: boolean; onClick: () => void; children: ReactNode }

function BarButton(props: BarButtonProps) {
  return (
    <button
      type="button"
      className="min-h-11 rounded-card px-3.5 underline-offset-3 hover:underline"
      {...props}
    />
  )
}

function saveAs(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: 'application/x-bibtex' }))
  const link = document.createElement('a')
  link.href = url
  link.download = name
  link.click()
  URL.revokeObjectURL(url)
}
