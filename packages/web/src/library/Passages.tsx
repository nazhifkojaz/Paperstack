import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { MIN_PASSAGE_SEARCH, passagesQuery } from '@/library/papers'
import { Button } from '@/ui/Button'

type Props = { q: string; collection: string | undefined }

/** Leads to the passages below, if there are any. */
export function ToPassages({ q, collection }: Props) {
  const { data } = useQuery(passagesQuery(q, collection))
  if (!data?.length) return null
  return (
    <Button look="link" onClick={() => document.getElementById('passages')?.focus()}>
      Passages in the text
    </Button>
  )
}

/** Where the words, or something close in meaning, appear inside papers. */
export function Passages({ q, collection }: Props) {
  const passages = useQuery(passagesQuery(q, collection))
  if (q.length < MIN_PASSAGE_SEARCH) return null
  if (passages.isPending) return <p role="status">Looking inside your papers</p>
  if (passages.isError) {
    return <p role="status">Searching inside your papers didn’t work. Try again in a minute.</p>
  }
  if (passages.data.length === 0) return null

  return (
    <section aria-labelledby="passages">
      <h2 id="passages" tabIndex={-1} className="mb-2 text-[0.9375rem] font-semibold">
        Inside your papers
      </h2>
      <ul>
        {passages.data.map(({ paper_id, page, key, title, parts }, place) => (
          <li key={place} className="border-t border-soft">
            <Link
              to="/papers/$paperId"
              params={{ paperId: paper_id }}
              search={{ page }}
              className="group grid gap-x-4 gap-y-1 py-3 sm:grid-cols-[10rem_minmax(0,1fr)]"
            >
              <span className="font-mono wrap-anywhere" title={title}>
                <span className="block">{key ?? title}</span> page {page}
              </span>
              <span className="font-serif text-[1.0625rem] leading-snug underline-offset-3 group-hover:underline">
                {parts.map(({ text, match }, at) =>
                  match ? <mark key={at}>{text}</mark> : <span key={at}>{text}</span>,
                )}
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  )
}
