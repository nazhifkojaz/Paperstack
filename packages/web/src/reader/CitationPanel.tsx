import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { exportPapers, getPaperDetails, lookUpPaperDetails, type Paper } from 'api-client'
import { type SubmitEvent, useId, useState } from 'react'
import { ask, messageOf } from '@/api'
import { DetailsDialog } from '@/library/DetailsDialog'
import { refreshPapers } from '@/library/papers'
import { PanelBody } from '@/reader/SidePanel'
import { Button } from '@/ui/Button'
import { Problem } from '@/ui/Field'

export function CitationPanel({ paper }: { paper: Paper }) {
  const path = { paper_id: paper.id }
  const details = useQuery({
    queryKey: ['details', paper.id],
    queryFn: ({ signal }) => ask(getPaperDetails({ signal, path })),
  })
  const bibtex = useQuery({
    queryKey: ['bibtex', paper.id],
    queryFn: ({ signal }) => ask(exportPapers({ signal, body: { paper_ids: [paper.id] } })),
  })
  const [isEditing, setIsEditing] = useState(false)
  const problem = details.error ?? bibtex.error

  return (
    <PanelBody>
      {problem && <Problem>{messageOf(problem)}</Problem>}
      {details.data && (
        <div className="flex flex-col gap-1.5 wrap-break-word">
          <h2 className="font-serif text-[1.375rem] leading-tight font-medium">
            {details.data.title}
          </h2>
          <p>{details.data.authors ?? 'No authors yet'}</p>
          <p className="font-mono text-[0.9375rem] text-soft">
            {details.data.year}
            {details.data.year && details.data.doi && ', '}
            {details.data.doi && (
              <a
                href={`https://doi.org/${encodeURI(details.data.doi)}`}
                target="_blank"
                rel="noopener noreferrer"
                className="underline underline-offset-3"
              >
                {details.data.doi}
              </a>
            )}
          </p>
        </div>
      )}
      {bibtex.data && (
        <pre
          tabIndex={0}
          aria-label="BibTeX"
          className="shrink-0 overflow-x-auto bg-stock-raised px-4 py-3.5 font-mono"
        >
          {bibtex.data.bibtex.trim()}
        </pre>
      )}
      <div className="flex flex-wrap gap-2">
        <CopyBibtex key={bibtex.data?.bibtex} text={bibtex.data?.bibtex} />
        <Button onClick={() => setIsEditing(true)}>Edit</Button>
      </div>
      <LookUp paperId={paper.id} />
      {isEditing && <DetailsDialog paper={paper} onClose={() => setIsEditing(false)} />}
    </PanelBody>
  )
}

function CopyBibtex({ text }: { text: string | undefined }) {
  const [isCopied, setIsCopied] = useState(false)
  return (
    <Button
      look="solid"
      disabled={!text}
      onClick={() => {
        void navigator.clipboard.writeText(text ?? '').then(() => setIsCopied(true))
      }}
    >
      {isCopied ? 'Copied' : 'Copy BibTeX'}
    </Button>
  )
}

function LookUp({ paperId }: { paperId: string }) {
  const queryClient = useQueryClient()
  const field = useId()
  const [typed, setTyped] = useState('')
  const lookUp = useMutation({
    mutationFn: (identifier: string) =>
      ask(lookUpPaperDetails({ path: { paper_id: paperId }, body: { identifier } })),
    onSuccess: () => {
      setTyped('')
      return refreshPapers(queryClient)
    },
  })
  return (
    <form
      onSubmit={(event: SubmitEvent) => {
        event.preventDefault()
        if (typed.trim()) lookUp.mutate(typed.trim())
      }}
      className="flex flex-col gap-1 border-t border-rule pt-3.5"
    >
      <label htmlFor={field}>Wrong details? Look it up by DOI or ISBN</label>
      <div className="flex gap-2">
        <input
          id={field}
          value={typed}
          minLength={5}
          maxLength={255}
          spellCheck={false}
          onChange={(event) => setTyped(event.target.value)}
          className="h-11 min-w-0 flex-1 border-b border-soft bg-transparent font-mono text-[0.9375rem]"
        />
        <Button type="submit" disabled={!typed.trim() || lookUp.isPending}>
          Look up
        </Button>
      </div>
      {lookUp.isError && <Problem>{messageOf(lookUp.error)}</Problem>}
      {lookUp.isSuccess && <p role="status">Filled in and saved.</p>}
    </form>
  )
}
