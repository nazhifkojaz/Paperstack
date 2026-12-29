import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { type Briefing, type Paper, type Piece, type Point, writeBriefing } from 'api-client'
import { Fragment, type ReactNode, useEffect } from 'react'
import { ask, messageOf } from '@/api'
import { labelOf } from '@/chat/names'
import { briefingQuery, byId } from '@/collection/queries'
import { asSentences, papersIn } from '@/collection/sentences'
import { Suggestions } from '@/collection/Suggestions'
import { modelLine, useModel } from '@/credits'
import { countOf } from '@/library/papers'
import { creditsQuery } from '@/queries'
import { collectionRoute } from '@/router'
import { Button, buttonClass } from '@/ui/Button'
import { Problem } from '@/ui/Field'

type Props = {
  id: string
  papers: Paper[]
  picked: string | undefined
  onPick: (paper: string | null) => void
}

/** What the papers say together, and what to read next. */
export function InsightsTab({ id, papers, picked, onPick }: Props) {
  const queryClient = useQueryClient()
  const { data: briefing, error } = useQuery(briefingQuery(id))
  const isWriting = briefing?.state === 'writing'
  useEffect(() => {
    if (!isWriting) return
    return () => void queryClient.invalidateQueries({ queryKey: creditsQuery.queryKey })
  }, [isWriting, queryClient])

  return (
    <div className="flex max-w-270 flex-col gap-8">
      {!briefing && !error && <p role="status">Getting the briefing</p>}
      {error && <Problem>{messageOf(error)}</Problem>}
      {briefing && (
        <>
          <Status id={id} papers={papers} briefing={briefing} />
          {hasText(briefing) && (
            <Text briefing={briefing} papers={papers} picked={picked} onPick={onPick} />
          )}
        </>
      )}
      <Suggestions id={id} count={papers.length} />
    </div>
  )
}

function hasText({ text, disagreements, gaps, lineages }: Briefing): boolean {
  return [text, disagreements, gaps, lineages].some(({ length }) => length > 0)
}

type StatusProps = { id: string; papers: Paper[]; briefing: Briefing }

function Status({ id, papers, briefing }: StatusProps) {
  const queryClient = useQueryClient()
  const model = useModel('analysis')
  const write = useMutation({
    mutationFn: () => ask(writeBriefing({ path: { collection_id: id } })),
    onSuccess: (briefing) =>
      queryClient.setQueryData<Briefing>(briefingQuery(id).queryKey, briefing),
  })
  const { state, error, is_outdated, papers_used, papers_over_limit } = briefing
  const isFirst = !hasText(briefing)
  const missing = papers.filter(({ summary }) => summary !== 'ready')
  const canWrite = papers.length - missing.length >= 2

  if (state === 'writing' || write.isPending) {
    return (
      <div role="status" className="flex max-w-100 flex-col gap-2">
        {isFirst
          ? 'Writing the briefing. It takes about a minute.'
          : 'Writing it again, which takes about a minute. This is the one from before.'}
        <span aria-hidden className="working-bar" />
      </div>
    )
  }
  return (
    <div className="flex flex-col items-start gap-3">
      {isFirst ? (
        <>
          <h2 className="font-serif text-[1.75rem] leading-tight font-medium">
            What do these papers say together?
          </h2>
          <p className="max-w-prose text-[0.9375rem]">
            {canWrite
              ? 'A briefing of a page: what they agree on, where they disagree, and what none of them looked at.'
              : 'A briefing needs the summaries of at least two papers. Fill in the table under Compare first.'}
          </p>
        </>
      ) : (
        <p>
          Written from {countOf(papers_used, 'paper')}.
          {papers_over_limit > 0 && ` ${papers_over_limit} more didn’t fit.`}
          {is_outdated && ' The papers or their summaries have changed since.'}
        </p>
      )}
      {missing.length > 0 && canWrite && (
        <p>
          {missing.length > 3
            ? `${missing.length} papers aren’t`
            : `${missing.map(labelOf).join(' and ')} ${missing.length === 1 ? 'isn’t' : 'aren’t'}`}{' '}
          summarised yet, so {missing.length === 1 ? 'it is' : 'they are'} left out.
        </p>
      )}
      {(write.error ?? (state === 'failed' || null)) && (
        <Problem>
          {write.error ? messageOf(write.error) : (error ?? 'Writing it didn’t work.')}
        </Problem>
      )}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
        {canWrite && (isFirst || is_outdated || state === 'failed' || missing.length > 0) && (
          <>
            <Button
              look={isFirst ? 'solid' : 'outline'}
              disabled={model.isOut}
              onClick={() => write.mutate()}
            >
              {isFirst ? 'Write the briefing' : 'Write it again'}
            </Button>
            <span className="text-[0.8125rem] text-soft">{modelLine(model)}</span>
          </>
        )}
        {missing.length > 0 && <ToCompare isMain={!canWrite} />}
      </div>
    </div>
  )
}

function ToCompare({ isMain }: { isMain: boolean }) {
  return (
    <Link
      from={collectionRoute.fullPath}
      to="."
      search={(search) => ({ ...search, tab: 'compare' as const })}
      className={buttonClass(isMain ? 'solid' : 'link')}
    >
      {isMain ? 'Go to Compare' : 'Fill in Compare'}
    </Link>
  )
}

type TextProps = Omit<Props, 'id'> & { briefing: Briefing }

function Text({ briefing, papers, picked, onPick }: TextProps) {
  const known = byId(papers)
  const uses = countUses(briefing)
  const paper = known.get(picked ?? '')
  const used = papers.filter(({ id }) => uses.has(id))
  const name = (id: string) => {
    const paper = known.get(id)
    return (
      paper && <PaperName paper={paper} isPicked={id === picked} onPick={onPick} key={id} />
    )
  }
  const shown = { name, picked: picked ?? '' }
  const { text, themes, disagreements, gaps, lineages } = briefing
  return (
    <>
      {used.length > 0 && (
        <section aria-label="Papers in the briefing" className="flex flex-col gap-2">
          <p>Pick a paper to see where the briefing uses it.</p>
          <div className="flex flex-wrap gap-2">
            {used.map((paper) => {
              const isPicked = paper.id === picked
              return (
                <button
                  key={paper.id}
                  type="button"
                  aria-pressed={isPicked}
                  title={paper.title}
                  onClick={() => onPick(isPicked ? null : paper.id)}
                  className="card flex min-h-11 items-center gap-2.5 px-3 font-mono text-[0.9375rem] hover:bg-stock-raised aria-pressed:outline-2 aria-pressed:outline-stamp"
                >
                  {labelOf(paper)} <span className="text-soft">{uses.get(paper.id)}×</span>
                </button>
              )
            })}
          </div>
          {paper && (
            <p className="flex flex-wrap items-center gap-x-3">
              <span className="font-serif text-[1.0625rem]">{paper.title}</span>
              <Link
                to="/papers/$paperId"
                params={{ paperId: paper.id }}
                className={buttonClass('link')}
              >
                Open paper
              </Link>
            </p>
          )}
        </section>
      )}

      {text.length > 0 && (
        <Section title="What they say together">
          <div className="flex max-w-[68ch] flex-col gap-3 font-serif text-[1.1875rem] leading-normal">
            {text.map((paragraph, at) => (
              <p key={at}>
                <Words pieces={paragraph} {...shown} />
              </p>
            ))}
          </div>
          <Points points={themes} {...shown} />
        </Section>
      )}
      {disagreements.length > 0 && (
        <Section title="Where they disagree">
          <Points points={disagreements} {...shown} />
        </Section>
      )}
      {lineages.length > 0 && (
        <Section title="How the ideas developed">
          <Points points={lineages} {...shown} />
        </Section>
      )}
      {gaps.length > 0 && (
        <Section title="What’s missing">
          <Points points={gaps} {...shown} />
        </Section>
      )}
    </>
  )
}

/** In how many sentences and points each paper comes up. */
function countUses({ text, themes, disagreements, gaps, lineages }: Briefing) {
  const points = [...themes, ...disagreements, ...gaps, ...lineages]
  const uses = new Map<string, number>()
  for (const ids of [...text.flatMap(asSentences).map(papersIn), ...points.map(papersOf)]) {
    for (const id of ids) uses.set(id, (uses.get(id) ?? 0) + 1)
  }
  return uses
}

const papersOf = ({ text, papers }: Point) => new Set([...papers, ...papersIn(text)])

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-3">
      <h2 className="font-serif text-[1.75rem] leading-tight font-medium">{title}</h2>
      {children}
    </section>
  )
}

type Shown = { name: (id: string) => ReactNode; picked: string }

/** Text with the names of papers in it. Sentences about the picked one are marked. */
function Words({ pieces, name, picked }: Shown & { pieces: Piece[] }) {
  return asSentences(pieces).map((sentence, at) => {
    const words = sentence.map(({ text, paper_id }, at) => (
      <Fragment key={at}>
        {paper_id && sentence[at - 1]?.paper_id && ' '}
        {paper_id ? name(paper_id) : text}
      </Fragment>
    ))
    return (
      <Fragment key={at}>
        {at > 0 && ' '}
        {papersIn(sentence).has(picked) ? <mark>{words}</mark> : words}
      </Fragment>
    )
  })
}

function Points({ points, name, picked }: Shown & { points: Point[] }) {
  return (
    <ul>
      {points.map((point, at) => {
        const named = papersIn(point.text)
        const others = point.papers.filter((id) => !named.has(id))
        const title = papersOf(point).has(picked) ? <mark>{point.title}</mark> : point.title
        return (
          <li key={at} className="flex flex-col gap-1 border-t border-soft py-3.5">
            <h3 className="text-base font-semibold">{title}</h3>
            <p className="max-w-[75ch] text-[0.9375rem]">
              <Words pieces={point.text} name={name} picked={picked} />
            </p>
            {others.length > 0 && (
              <p className="flex flex-wrap gap-x-1.5">{others.map(name)}</p>
            )}
          </li>
        )
      })}
    </ul>
  )
}

type PaperNameProps = { paper: Paper; isPicked: boolean; onPick: Props['onPick'] }

function PaperName({ paper, isPicked, onPick }: PaperNameProps) {
  return (
    <button
      type="button"
      aria-pressed={isPicked}
      title={paper.title}
      onClick={() => onPick(isPicked ? null : paper.id)}
      className={`border-b px-0.5 font-mono text-[0.9375rem] leading-tight hover:bg-stock-raised ${isPicked ? 'border-ink text-ink' : 'border-stamp text-stamp in-[mark]:border-ink in-[mark]:text-ink'}`}
    >
      {labelOf(paper)}
    </button>
  )
}
