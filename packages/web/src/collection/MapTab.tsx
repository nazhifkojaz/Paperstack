import type { Line, Paper } from 'api-client'
import { Link } from '@tanstack/react-router'
import { type ReactNode, useMemo, useState } from 'react'
import { messageOf } from '@/api'
import { labelOf } from '@/chat/names'
import { CARD, drawMap, pathBetween } from '@/collection/map'
import { byId, useConnections } from '@/collection/queries'
import { authorLine } from '@/library/papers'
import { Button, buttonClass } from '@/ui/Button'
import { Problem } from '@/ui/Field'

/** With more papers than this, a drawing is only a tangle. */
const MOST_ON_MAP = 60

/** On a phone, two papers would fill the screen. */
const FITS_MAP = '(min-width: 40rem)'

const NO_LINES: Line[] = []

type Props = {
  id: string
  papers: Paper[]
  picked: string | undefined
  onPick: (paper: string | null) => void
}

/** The papers by year, and which of them cite or resemble each other. */
export function MapTab({ id, papers, picked, onPick }: Props) {
  const { connections, isWorking, error, hasFailed, again } = useConnections(id)
  const [isList, setIsList] = useState(
    () => papers.length > MOST_ON_MAP || !window.matchMedia(FITS_MAP).matches,
  )
  const [shown, setShown] = useState({ cites: true, similar: false })
  const lines = connections?.lines ?? NO_LINES
  const paper = papers.find((other) => other.id === picked)
  const unknown = connections?.without_references.length ?? 0

  return (
    <>
      <div className="flex flex-wrap items-center gap-x-5 gap-y-1">
        <p className="text-[0.9375rem]">
          {isList
            ? 'Papers by year. Pick one to see what it cites here.'
            : 'Papers run left to right by year. Pick one to see what it cites here.'}
        </p>
        <div className="flex flex-wrap items-center gap-x-5 sm:ml-auto">
          {!isList &&
            (
              [
                ['cites', 'Citations'],
                ['similar', 'Similar content'],
              ] as const
            ).map(([kind, name]) => (
              <label key={kind} className="flex min-h-11 items-center gap-2">
                <input
                  type="checkbox"
                  checked={shown[kind]}
                  onChange={(event) => setShown({ ...shown, [kind]: event.target.checked })}
                  className="size-4.5 accent-stamp"
                />
                {name}
              </label>
            ))}
          <Button look="link" onClick={() => setIsList(!isList)}>
            {isList ? 'Show as a map' : 'Show as a list'}
          </Button>
        </div>
      </div>

      {isWorking && (
        <div role="status" className="flex max-w-80 flex-col gap-2">
          Finding out what they cite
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

      {isList ? (
        <PaperList papers={papers} lines={lines} picked={picked} onPick={onPick} />
      ) : (
        <Drawn papers={papers} lines={lines} shown={shown} picked={picked} onPick={onPick} />
      )}

      {!isWorking && connections && (
        <p className="max-w-prose text-soft">
          The citations come from OpenAlex, which doesn’t know all of them.
          {unknown > 0 &&
            ` It has none for ${unknown === papers.length ? 'these papers' : unknown === 1 ? 'one of these papers' : `${unknown} of these papers`}. A DOI in the details of a paper helps.`}
        </p>
      )}
      {(connections?.papers_over_limit ?? 0) > 0 && (
        <p className="text-soft">
          Only the {papers.length - (connections?.papers_over_limit ?? 0)} papers that were
          added last have lines.
        </p>
      )}
      {!isList && paper && (
        <section
          aria-label="Picked paper"
          className="card z-10 mt-auto sm:sticky sm:bottom-0 flex flex-wrap items-start gap-x-10 gap-y-3 px-5 py-4"
        >
          <About paper={paper} papers={papers} lines={lines} onPick={onPick} hasTitle />
        </section>
      )}
    </>
  )
}

type LinesProps = Omit<Props, 'id'> & { lines: Line[] }

function Drawn({
  papers,
  lines,
  shown,
  picked,
  onPick,
}: LinesProps & { shown: Record<Line['kind'], boolean> }) {
  const { width, height, years, spots } = useMemo(() => drawMap(papers, lines), [papers, lines])
  const drawn = lines.filter(({ kind }) => shown[kind])
  // The ones of the picked paper on top.
  const isHot = ({ source, target }: Line) => source === picked || target === picked
  const sorted = [...drawn.filter((line) => !isHot(line)), ...drawn.filter(isHot)]
  return (
    <div
      role="region"
      aria-label="Map"
      tabIndex={0}
      className="shrink-0 overflow-x-auto border-y border-soft"
    >
      <div className="relative" style={{ width, height }}>
        {years.map(({ label, x, isEmpty }) => (
          <span
            key={label}
            className={`absolute top-3 font-mono text-[1.0625rem] ${isEmpty ? 'text-soft' : ''}`}
            style={{ left: x }}
          >
            {label}
          </span>
        ))}
        <svg aria-hidden width={width} height={height} fill="none" className="absolute inset-0">
          {sorted.map((line) => {
            const from = spots.get(line.source)
            const to = spots.get(line.target)
            if (!from || !to) return null
            return (
              <path
                key={`${line.kind} ${line.source} ${line.target}`}
                d={pathBetween(from, to)}
                strokeDasharray={line.kind === 'similar' ? '5 5' : undefined}
                className={
                  isHot(line)
                    ? 'stroke-stamp [stroke-width:2.5]'
                    : `stroke-soft ${picked ? 'opacity-40' : ''}`
                }
              />
            )
          })}
        </svg>
        <ul>
          {papers.map((paper) => {
            const spot = spots.get(paper.id)
            const isPicked = paper.id === picked
            return (
              <li key={paper.id}>
                <button
                  type="button"
                  aria-pressed={isPicked}
                  title={paper.title}
                  onClick={() => onPick(isPicked ? null : paper.id)}
                  className={`card absolute flex flex-col px-3 py-2 text-left hover:bg-stock-raised ${isPicked ? 'outline-2 outline-stamp' : ''}`}
                  style={{ left: spot?.x, top: spot?.y, ...CARD }}
                >
                  <span className="font-mono text-soft">{paper.key ?? 'no author'}</span>
                  <span className="line-clamp-2 font-serif text-[0.9375rem] leading-tight">
                    {paper.title}
                  </span>
                </button>
              </li>
            )
          })}
        </ul>
      </div>
    </div>
  )
}

function PaperList({ papers, lines, picked, onPick }: LinesProps) {
  const years = [...Map.groupBy(papers, ({ year }) => year)]
  return (
    <div className="flex flex-col">
      {years.map(([year, group]) => (
        <section
          key={year}
          className="grid gap-x-4 border-t border-soft py-2 sm:grid-cols-[5rem_minmax(0,1fr)]"
        >
          <h2 className="py-2 font-mono text-[1.0625rem]">{year ?? 'No year'}</h2>
          <ul className="flex flex-col gap-1.5">
            {group.map((paper) => {
              const isPicked = paper.id === picked
              const count = (end: 'source' | 'target') =>
                lines.filter((line) => line.kind === 'cites' && line[end] === paper.id).length
              return (
                <li key={paper.id} className="card">
                  <button
                    type="button"
                    aria-expanded={isPicked}
                    onClick={() => onPick(isPicked ? null : paper.id)}
                    className="flex min-h-11 w-full flex-wrap items-baseline gap-x-4 px-4 py-2.5 text-left hover:bg-stock-raised"
                  >
                    <span className="min-w-0 flex-[1_1_16rem] font-serif text-[1.0625rem] leading-tight">
                      {paper.title}
                    </span>
                    <span className="font-mono text-[0.8125rem] text-soft">
                      cites {count('source')} here, cited by {count('target')}
                    </span>
                  </button>
                  {isPicked && (
                    <div className="flex flex-wrap items-start gap-x-10 gap-y-3 border-t border-rule px-4 py-3">
                      <About paper={paper} papers={papers} lines={lines} onPick={onPick} />
                    </div>
                  )}
                </li>
              )
            })}
          </ul>
        </section>
      ))}
    </div>
  )
}

type AboutProps = Pick<LinesProps, 'papers' | 'lines' | 'onPick'> & {
  paper: Paper
  hasTitle?: boolean
}

function About({ paper, papers, lines, onPick, hasTitle }: AboutProps) {
  const known = byId(papers)
  const others = (kind: Line['kind'], from: 'source' | 'target', to: 'source' | 'target') =>
    lines.flatMap((line) =>
      line.kind === kind && line[from] === paper.id ? (known.get(line[to]) ?? []) : [],
    )
  const names = (found: Paper[]): ReactNode =>
    found.length === 0
      ? 'none here'
      : found.map((other) => (
          <button
            key={other.id}
            type="button"
            title={other.title}
            onClick={() => onPick(other.id)}
            className="mr-2 inline-flex min-h-6 items-center font-mono text-stamp underline-offset-3 hover:underline"
          >
            {labelOf(other)}
          </button>
        ))
  return (
    <>
      <div className="flex min-w-0 flex-[2_1_22rem] flex-col gap-1">
        {hasTitle && (
          <h2 className="font-serif text-xl leading-tight font-medium">{paper.title}</h2>
        )}
        <p className="text-soft">{authorLine(paper)}</p>
        {paper.about && <p className="line-clamp-3 text-[0.9375rem]">{paper.about}</p>}
      </div>
      <dl className="grid flex-[1_1_14rem] grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-0.5">
        <dt className="font-semibold">Cites</dt>
        <dd>{names(others('cites', 'source', 'target'))}</dd>
        <dt className="font-semibold">Cited by</dt>
        <dd>{names(others('cites', 'target', 'source'))}</dd>
        <dt className="font-semibold">Similar</dt>
        <dd>
          {names([
            ...others('similar', 'source', 'target'),
            ...others('similar', 'target', 'source'),
          ])}
        </dd>
      </dl>
      <Link
        to="/papers/$paperId"
        params={{ paperId: paper.id }}
        className={buttonClass('solid')}
      >
        Open paper
      </Link>
    </>
  )
}
