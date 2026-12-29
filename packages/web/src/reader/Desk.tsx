import { useQuery } from '@tanstack/react-query'
import type { Highlight, NewHighlight, Paper } from 'api-client'
import { useState } from 'react'
import { messageOf } from '@/api'
import { Header } from '@/reader/Header'
import {
  type ColorName,
  highlightsQuery,
  isSaved,
  useAddHighlight,
  useChangeHighlight,
  useDeleteHighlight,
} from '@/reader/highlights'
import { NotesPanel } from '@/reader/NotesPanel'
import { Outline } from '@/reader/Outline'
import { Pages } from '@/reader/Pages'
import { useKeepPlace } from '@/reader/place'
import { usePlacing } from '@/reader/placing'
import type { Pdf } from '@/reader/pdf/openPdf'
import type { PaperView } from '@/reader/pdf/PaperView'
import { useIsWide, usePanel } from '@/reader/panel'
import { Message } from '@/reader/ReaderPage'
import { Toolbar } from '@/reader/Toolbar'
import { usePdf } from '@/reader/usePdf'
import { paperRoute } from '@/router'
import { buttonClass } from '@/ui/Button'

/** The marker: with it on, whatever is selected gets its colour at once. */
export type Marker = { isOn: boolean; color: ColorName; draws: 'text' | 'box' }

/** A paper to read, with its outline on one side and the notes on the other. */
export function Desk({ paper }: { paper: Paper }) {
  const address = `/v1/pdfs/${paper.id}/content`
  const { pdf, share, problem } = usePdf(address)
  if (problem) {
    return (
      <Message
        title={paper.title}
        action={
          <a href={address} download className={buttonClass('solid')}>
            Download the file
          </a>
        }
      >
        {problem}
      </Message>
    )
  }
  if (pdf) return <OpenDesk paper={paper} pdf={pdf} />
  return (
    <div className="flex h-dvh flex-col">
      <Header paper={paper} />
      <main className="grid flex-1 place-items-center p-4">
        <div role="status" className="flex w-56 flex-col gap-2">
          <span>Opening the paper</span>
          {share === null ? (
            <span className="working-bar" />
          ) : (
            <span className="h-1 bg-rule">
              <span className="block h-1 bg-ink" style={{ width: `${share * 100}%` }} />
            </span>
          )}
        </div>
      </main>
    </div>
  )
}

const NO_HIGHLIGHTS: Highlight[] = []

function OpenDesk({ paper, pdf }: { paper: Paper; pdf: Pdf }) {
  const { page } = paperRoute.useSearch()
  const [start] = useState(page ?? paper.last_page ?? 1)
  const [view, setView] = useState<PaperView | null>(null)
  const [panel, setPanel] = usePanel()
  const isWide = useIsWide()

  const query = useQuery(highlightsQuery(paper.id))
  const { placed: highlights, lost } = usePlacing(
    paper.id,
    pdf,
    query.data?.highlights ?? NO_HIGHLIGHTS,
  )

  const [marker, setMarker] = useState<Marker>({
    isOn: false,
    color: 'findings',
    draws: 'text',
  })
  const [chosen, setChosen] = useState<string | null>(null)
  const [hiddenSets, setHiddenSets] = useState<ReadonlySet<string>>(new Set())
  const [target, setTarget] = useState<string | undefined>()

  const adding = useAddHighlight(paper.id, setChosen)
  const changing = useChangeHighlight(paper.id)
  const removing = useDeleteHighlight(paper.id)
  const failed = [adding, changing, removing].find(({ isError }) => isError)

  const shown = highlights.filter(({ set_id }) => !hiddenSets.has(set_id))

  const own = query.data?.sets.filter(({ is_auto }) => !is_auto) ?? []
  const goesTo = own.find(({ id }) => id === target) ?? own.at(-1)

  const add = (parts: Omit<NewHighlight, 'set_id'>[]) => {
    if (goesTo) {
      // In a hidden set, it would disappear the moment it is made.
      setHiddenSets((hidden) => new Set([...hidden].filter((id) => id !== goesTo.id)))
    }
    for (const part of parts) adding.add({ ...part, ...(goesTo && { set_id: goesTo.id }) })
    if (isWide) setPanel('notes')
  }

  return (
    <div className="flex h-dvh flex-col">
      <Header paper={paper} notes={query.data && highlights.length} />
      <div className="relative flex min-h-0 flex-1">
        {view && <Outline paperId={paper.id} pdf={pdf} view={view} highlights={shown} />}
        <main id="main" aria-label="Paper" className="flex min-w-0 flex-1 flex-col">
          <Toolbar
            paper={paper}
            view={view}
            colors={query.data?.colors ?? []}
            marker={marker}
            onMarker={setMarker}
          />
          <Pages
            pdf={pdf}
            start={start}
            view={view}
            onView={setView}
            highlights={shown}
            colors={query.data?.colors ?? []}
            marker={marker}
            chosen={chosen}
            onAdd={add}
            onChoose={(id) => {
              setChosen(id)
              if (id) setPanel('notes')
            }}
            problem={failed && messageOf(failed.error)}
          />
          {view && <KeepPlace paper={paper} view={view} />}
        </main>
        {panel === 'notes' && (
          <NotesPanel
            paperId={paper.id}
            query={query}
            shown={shown}
            lost={lost}
            chosen={chosen}
            onChoose={(highlight) => {
              setChosen(highlight.id)
              const [box] = highlight.boxes
              view?.show(box ? view.placeOf(highlight.page, box) : highlight, 'middle')
            }}
            onClose={() => setPanel('none')}
            onChange={(highlight, change) => {
              if (isSaved(highlight)) changing.mutate({ id: highlight.id, ...change })
            }}
            onDelete={({ id }) => removing.mutate(id)}
            hiddenSets={hiddenSets}
            onHiddenSets={setHiddenSets}
            target={goesTo?.id}
            onTarget={setTarget}
          />
        )}
      </div>
    </div>
  )
}

function KeepPlace({ paper, view }: { paper: Paper; view: PaperView }) {
  useKeepPlace(paper, view)
  return null
}
