import { useMutation } from '@tanstack/react-query'
import { exportCollection, exportPapers, type Paper } from 'api-client'
import { ask, messageOf } from '@/api'
import { collectionRoute } from '@/router'
import { Button } from '@/ui/Button'
import { Dialog, DialogButtons } from '@/ui/Dialog'
import { Problem } from '@/ui/Field'
import { fileName, saveAs } from '@/ui/saveAs'

type Props = { name: string; papers: Paper[]; onClose: () => void }

export function ExportDialog({ name, papers, onClose }: Props) {
  const { collectionId } = collectionRoute.useParams()
  const save = useMutation({
    mutationFn: async (kind: 'bibtex' | 'list') => {
      if (kind === 'bibtex') {
        const paper_ids = papers.map(({ id }) => id)
        const { bibtex } = await ask(exportPapers({ body: { paper_ids } }))
        saveAs(`${fileName(name)}.bib`, bibtex, 'application/x-bibtex')
      } else {
        const list = await ask(
          exportCollection({
            path: { collection_id: collectionId },
            query: { format: 'markdown' },
            parseAs: 'text',
          }),
        )
        saveAs(`${fileName(name)}.md`, String(list), 'text/markdown')
      }
    },
    onSuccess: onClose,
  })
  const choices = [
    ['bibtex', 'BibTeX', 'For LaTeX, Zotero and other reference managers.'],
    ['list', 'Reading list', 'Every paper with a line about it, in Markdown.'],
  ] as const
  return (
    <Dialog title={`Export “${name}”`} onClose={onClose}>
      <ul className="flex flex-col gap-2">
        {choices.map(([kind, title, text]) => (
          <li key={kind}>
            <button
              type="button"
              disabled={save.isPending}
              onClick={() => save.mutate(kind)}
              className="w-full rounded-card border border-soft px-4 py-3 text-left hover:bg-stock-raised"
            >
              <span className="block font-semibold">{title}</span>
              {text}
            </button>
          </li>
        ))}
      </ul>
      {save.isError && <Problem>{messageOf(save.error)}</Problem>}
      <DialogButtons>
        <Button look="quiet" onClick={onClose}>
          Cancel
        </Button>
      </DialogButtons>
    </Dialog>
  )
}
