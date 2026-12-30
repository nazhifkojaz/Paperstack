import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouterState } from '@tanstack/react-router'
import type { Highlight, NewHighlight, Paper } from 'api-client'
import { useEffect, useEffectEvent, useRef, useState } from 'react'
import { messageOf } from '@/api'
import { Chat } from '@/chat/Chat'
import { ChatPanel } from '@/chat/ChatPanel'
import type { Citation } from '@/chat/citations'
import { useAutoHighlighting } from '@/reader/autoHighlight'
import { CitationPanel } from '@/reader/CitationPanel'
import { type Evidence, findEvidence } from '@/reader/evidence'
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
import { type Passage, questionAbout, type Task } from '@/reader/passage'
import { useKeepPlace } from '@/reader/place'
import { usePlacing } from '@/reader/placing'
import type { Pdf } from '@/reader/pdf/openPdf'
import type { PaperView } from '@/reader/pdf/PaperView'
import { usePanel } from '@/reader/panel'
import { useSections } from '@/reader/sections'
import { SummaryPanel } from '@/reader/SummaryPanel'
import { Toolbar } from '@/reader/Toolbar'
import { usePdf } from '@/reader/usePdf'
import { paperRoute } from '@/router'
import { buttonClass } from '@/ui/Button'
import { Message } from '@/ui/Message'
import { useIsVeryWide, useIsWide } from '@/ui/screen'
import { PanelBody, SidePanel } from '@/ui/SidePanel'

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
const PANEL_NAMES = {
  notes: 'Notes',
  chat: 'Chat',
  summary: 'Summary',
  citation: 'Citation',
}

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

  const isScan = paper.problem === 'no_text'
  const queryClient = useQueryClient()
  const [chat] = useState(() => new Chat({ kind: 'paper', id: paper.id }, queryClient))
  useEffect(() => () => chat.stop(), [chat])
  const auto = useAutoHighlighting(paper.id)
  const [flash, setFlash] = useState<(Evidence & { since: number }) | null>(null)

  const sections = useSections(paper.id, pdf)
  const isOutlineBeside = useIsVeryWide()
  const [isOutlineOpen, setIsOutlineOpen] = useState(false)
  const hasOutline = view !== null && sections.length > 1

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

  const askAbout = (how: Task | 'ask', passage: Passage) => {
    setPanel('chat')
    if (how !== 'ask' && !chat.isBusy) void chat.ask(questionAbout(passage, how))
    else chat.write({ quote: passage })
  }

  const showCited = async (citation: Citation) => {
    if (!view || citation.first > pdf.pageCount) return
    const found = await findEvidence(pdf, citation).catch(() => null)
    if (!isWide) setPanel('none')
    view.leave()
    const [box] = found?.boxes ?? []
    if (found && box) view.show(view.placeOf(found.page, box), 'middle')
    else view.show({ page: citation.first })
    setFlash(found && { ...found, since: Date.now() })
  }
  const onCite = (citation: Citation) => void showCited(citation)

  // Coming from an answer about several papers, to a place that it cites.
  const claim = useRouterState({ select: ({ location }) => location.state.claim })
  const isShown = useRef(false)
  const showClaim = useEffectEvent(() => {
    if (isShown.current || !claim) return
    isShown.current = true
    void showCited({ first: start, last: start, claim })
  })
  useEffect(() => {
    if (view) showClaim()
  }, [view])

  return (
    <div className="flex h-dvh flex-col">
      <Header paper={paper} notes={query.data && highlights.length} auto={auto} />
      <div className="relative flex min-h-0 flex-1">
        {hasOutline && isOutlineBeside && (
          <Outline sections={sections} view={view} highlights={shown} />
        )}
        <main id="main" aria-label="Paper" className="flex min-w-0 flex-1 flex-col">
          <Toolbar
            paper={paper}
            view={view}
            colors={query.data?.colors ?? []}
            marker={marker}
            onMarker={setMarker}
            outline={
              hasOutline && !isOutlineBeside
                ? { isOpen: isOutlineOpen, onToggle: () => setIsOutlineOpen(!isOutlineOpen) }
                : null
            }
          />
          <div className="relative flex min-h-0 flex-1">
            {hasOutline && !isOutlineBeside && isOutlineOpen && (
              <Outline
                sections={sections}
                view={view}
                highlights={shown}
                onClose={() => setIsOutlineOpen(false)}
              />
            )}
            <Pages
              pdf={pdf}
              start={start}
              view={view}
              onView={setView}
              highlights={shown}
              colors={query.data?.colors ?? []}
              marker={marker}
              chosen={chosen}
              flash={flash}
              onFlashed={() => setFlash(null)}
              onAdd={add}
              onAsk={askAbout}
              onChoose={(id) => {
                setChosen(id)
                if (id) setPanel('notes')
              }}
              problem={failed && messageOf(failed.error)}
            />
          </div>
          {view && <KeepPlace paper={paper} view={view} />}
        </main>
        {panel !== 'none' && (
          <SidePanel label={PANEL_NAMES[panel]}>
            {panel === 'notes' && (
              <NotesPanel
                paperId={paper.id}
                query={query}
                shown={shown}
                lost={lost}
                chosen={chosen}
                onChoose={(highlight) => {
                  if (highlight.id === chosen) return setChosen(null)
                  setChosen(highlight.id)
                  const [box] = highlight.boxes
                  view?.show(box ? view.placeOf(highlight.page, box) : highlight, 'middle')
                }}
                onClose={() => setPanel('none')}
                onChange={(highlight, change) => {
                  if (isSaved(highlight)) changing.mutate({ id: highlight.id, ...change })
                }}
                onDelete={({ id }) => removing.mutate(id)}
                onAsk={askAbout}
                onCite={onCite}
                auto={isScan ? null : auto}
                pageCount={pdf.pageCount}
                hiddenSets={hiddenSets}
                onHiddenSets={setHiddenSets}
                target={goesTo?.id}
                onTarget={setTarget}
              />
            )}
            {isScan && (panel === 'chat' || panel === 'summary') && <NoText />}
            {!isScan && panel === 'chat' && <ChatPanel chat={chat} onCite={onCite} />}
            {!isScan && panel === 'summary' && <SummaryPanel paperId={paper.id} />}
            {panel === 'citation' && <CitationPanel paper={paper} />}
          </SidePanel>
        )}
      </div>
    </div>
  )
}

function NoText() {
  return (
    <PanelBody>
      <h2 className="font-serif text-2xl leading-tight font-medium">
        This PDF has no text to read
      </h2>
      <p>
        Its pages are pictures, probably from a scanner. The assistant needs the words. You can
        still mark places with a box and write notes.
      </p>
    </PanelBody>
  )
}

function KeepPlace({ paper, view }: { paper: Paper; view: PaperView }) {
  useKeepPlace(paper, view)
  return null
}
