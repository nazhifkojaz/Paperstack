import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { addSuggestedPaper, type Suggestion } from 'api-client'
import { ask, messageOf } from '@/api'
import { useConnections } from '@/collection/queries'
import { refreshPapers } from '@/library/papers'
import { Button, buttonClass } from '@/ui/Button'
import { Problem } from '@/ui/Field'

/** Papers that several of these cite, but that aren't here. */
export function Suggestions({ id, count }: { id: string; count: number }) {
  const { connections, isWorking, error, hasFailed, again } = useConnections(id)
  const suggestions = connections?.suggestions ?? []
  const unknown = connections?.without_references.length ?? 0
  return (
    <section aria-labelledby="next" className="flex flex-col gap-3">
      <h2 id="next" className="font-serif text-[1.75rem] leading-tight font-medium">
        What to read next
      </h2>
      {isWorking && (
        <div role="status" className="flex max-w-80 flex-col gap-2">
          Looking at what these papers cite
          <span aria-hidden className="working-bar" />
        </div>
      )}
      {!isWorking && (error ?? hasFailed) && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <Problem>
            {error ? messageOf(error) : 'We couldn’t find out what these papers cite.'}
          </Problem>
          <Button onClick={again}>Try again</Button>
        </div>
      )}
      {suggestions.length > 0 && (
        <>
          <p className="text-[0.9375rem]">
            Several of these papers cite them, but they aren’t in this collection.
          </p>
          <ul className="grid grid-cols-[repeat(auto-fill,minmax(min(18rem,100%),1fr))] gap-4">
            {suggestions.map((suggestion) => (
              <li key={suggestion.id} className="grid">
                <Suggested id={id} count={count} suggestion={suggestion} />
              </li>
            ))}
          </ul>
        </>
      )}
      {!isWorking && !error && !hasFailed && suggestions.length === 0 && (
        <p className="max-w-prose text-[0.9375rem]">
          {count < 2
            ? 'With two or more papers here, you will see what they have in common to read.'
            : unknown > 0
              ? 'Nothing yet. We know what a paper cites from its DOI, and some papers here have none. You can add it in their details.'
              : 'There is no other paper that two of these cite.'}
        </p>
      )}
    </section>
  )
}

type SuggestedProps = { id: string; count: number; suggestion: Suggestion }

function Suggested({ id, count, suggestion }: SuggestedProps) {
  const { title, authors, year, doi, cited_by, paper_id, is_here } = suggestion
  const queryClient = useQueryClient()
  const add = useMutation({
    mutationFn: () =>
      ask(addSuggestedPaper({ path: { collection_id: id, work_id: suggestion.id } })),
    onSuccess: () => refreshPapers(queryClient),
  })
  const [first, ...others] = authors
  return (
    <article className="card flex flex-col gap-1.5 px-4.5 pt-3.5 pb-2.5">
      <p className="flex justify-between gap-3 border-b border-rule pb-2 font-mono text-soft">
        <span className="min-w-0 truncate">
          {first}
          {others.length === 1 ? ` and ${others[0]}` : others.length > 1 && ' and others'}
        </span>
        <span>{year}</span>
      </p>
      <h3 className="mt-1 font-serif text-[1.1875rem] leading-tight font-medium wrap-break-word">
        {paper_id ? (
          <Link
            to="/papers/$paperId"
            params={{ paperId: paper_id }}
            className="underline-offset-3 hover:underline"
          >
            {title}
          </Link>
        ) : doi ? (
          <a
            href={`https://doi.org/${encodeURI(doi)}`}
            target="_blank"
            rel="noopener noreferrer"
            className="underline-offset-3 hover:underline"
          >
            {title}
          </a>
        ) : (
          title
        )}
      </h3>
      {add.isError && <Problem>{messageOf(add.error)}</Problem>}
      {add.data?.paper.has_file === false && (
        <p>There is no free copy of it, so you have to add the PDF yourself.</p>
      )}
      <div className="mt-auto flex flex-wrap items-center justify-between gap-x-3">
        <span>
          Cited by {cited_by} of your {count}
        </span>
        {is_here || add.isSuccess ? (
          <span role="status" className="flex min-h-11 items-center text-soft">
            Added
          </span>
        ) : (
          <button
            type="button"
            disabled={add.isPending}
            aria-label={`${add.isPending ? 'Looking for a copy' : 'Add it here'}: ${title}`}
            onClick={() => add.mutate()}
            className={buttonClass('quiet', 'px-2! text-stamp')}
          >
            {add.isPending ? 'Looking for a copy' : 'Add it here'}
          </button>
        )}
      </div>
    </article>
  )
}
