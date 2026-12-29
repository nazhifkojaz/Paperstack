import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { generateSummary, type Paper, reindexPdf } from 'api-client'
import { ask, messageOf } from '@/api'
import { countOf, refreshPapers } from '@/library/papers'
import { Button } from '@/ui/Button'

export function PaperLink({ paper }: { paper: Paper }) {
  return (
    <Link
      to="/papers/$paperId"
      params={{ paperId: paper.id }}
      search={paper.last_page === null ? {} : { page: paper.last_page }}
      className="wrap-break-word underline-offset-3 hover:underline"
    >
      {paper.title}
    </Link>
  )
}

/** One bar per colour, longer for more highlights. */
export function HighlightMarks({ highlights }: Pick<Paper, 'highlights'>) {
  const total = highlights.reduce((sum, { count }) => sum + count, 0)
  if (total === 0) return null
  return (
    <span
      role="img"
      aria-label={countOf(total, 'highlight')}
      title={countOf(total, 'highlight')}
      className="flex flex-wrap gap-[3px]"
    >
      {highlights.map(({ color, count }) => (
        <span
          key={color}
          className="h-2.5"
          style={{ width: Math.min(4 + count * 4, 48), background: `var(--mark-${color})` }}
        />
      ))}
    </span>
  )
}

/** What the paper is about, or what is still going on with it. */
export function PaperAbout({ paper }: { paper: Paper }) {
  const { state, problem, summary, about } = paper
  if (state === 'working') {
    return (
      <div role="status" className="flex flex-col gap-2">
        <span>
          {paper.pages === null
            ? 'Finding its title and authors. You can open it now.'
            : 'Reading it for search. You can open it now.'}
        </span>
        <div className="working-bar" />
      </div>
    )
  }
  if (state === 'failed' && problem === 'no_text') {
    return <p>This scan has no text in it, so it can’t be searched.</p>
  }
  if (state === 'failed') {
    return <Retry paper={paper} text="Reading it for search didn’t work." action="Try again" />
  }
  if (state === 'none') {
    return <Retry paper={paper} text="It isn’t searchable yet." action="Make it searchable" />
  }
  if (summary === 'writing') {
    return (
      <div role="status" className="flex flex-col gap-2">
        <span>Writing a summary.</span>
        <div className="working-bar" />
      </div>
    )
  }
  if (about) return <p className="line-clamp-3">{about}</p>
  return <Summarize paper={paper} />
}

function Retry({ paper, text, action }: { paper: Paper; text: string; action: string }) {
  const queryClient = useQueryClient()
  const retry = useMutation({
    mutationFn: () => ask(reindexPdf({ path: { pdf_id: paper.id } })),
    onSuccess: () => refreshPapers(queryClient),
  })
  return (
    <div className="flex flex-col items-start gap-2">
      <p>{retry.isError ? messageOf(retry.error) : text}</p>
      <Button disabled={retry.isPending} onClick={() => retry.mutate()}>
        {action}
      </Button>
    </div>
  )
}

function Summarize({ paper }: { paper: Paper }) {
  const queryClient = useQueryClient()
  const write = useMutation({
    mutationFn: () => ask(generateSummary({ path: { pdf_id: paper.id } })),
    onSuccess: () => refreshPapers(queryClient),
  })
  return (
    <div className="flex flex-col items-start">
      {write.isError && <p>{messageOf(write.error)}</p>}
      {paper.summary === 'failed' && !write.isError && <p>The summary didn’t work.</p>}
      <Button look="link" disabled={write.isPending} onClick={() => write.mutate()}>
        {paper.summary === 'none' ? 'Write a short summary' : 'Try again'}
      </Button>
    </div>
  )
}
