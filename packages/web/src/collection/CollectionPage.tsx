import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import type { CollectionInfo, Paper } from 'api-client'
import { type ReactNode, useEffect, useState } from 'react'
import { isMissing, messageOf } from '@/api'
import { Chat } from '@/chat/Chat'
import { ChatPanel } from '@/chat/ChatPanel'
import { CompareTab } from '@/collection/CompareTab'
import { ExportDialog } from '@/collection/ExportDialog'
import { InsightsTab } from '@/collection/InsightsTab'
import { MapTab } from '@/collection/MapTab'
import { contentsQuery } from '@/collection/queries'
import { type CollectionSearch, type Tab, TABS } from '@/collection/search'
import { CollectionDialog, DeleteCollectionDialog } from '@/library/CollectionDialog'
import { PaperBrowser } from '@/library/PaperBrowser'
import { countOf } from '@/library/papers'
import { lookOf } from '@/library/search'
import { libraryQuery } from '@/queries'
import { collectionRoute } from '@/router'
import { Message } from '@/ui/Message'
import { setTheme, useTheme } from '@/theme'
import { Button } from '@/ui/Button'
import { Problem } from '@/ui/Field'
import { ThemeIcon } from '@/ui/icons'
import { useIsWide } from '@/ui/screen'
import { SidePanel } from '@/ui/SidePanel'

const TAB_NAMES: Record<Tab, string> = {
  papers: 'Papers',
  compare: 'Compare',
  map: 'Map',
  insights: 'Insights',
}

export function CollectionPage() {
  const { collectionId } = collectionRoute.useParams()
  // The key makes that nothing of one collection is still there in the next.
  return <Collection key={collectionId} id={collectionId} />
}

function Collection({ id }: { id: string }) {
  const search = collectionRoute.useSearch()
  const navigate = collectionRoute.useNavigate()
  const queryClient = useQueryClient()
  const contents = useQuery(contentsQuery(id))
  const info = useQuery(libraryQuery).data?.collections.find((other) => other.id === id)
  const tab = search.tab ?? 'papers'
  const name = info?.name ?? contents.data?.name ?? 'Collection'
  const papers = contents.data?.papers
  const isWide = useIsWide()

  const [chat] = useState(() => new Chat({ kind: 'collection', id }, queryClient))
  useEffect(() => () => chat.stop(), [chat])

  const change = (next: CollectionSearch, replace = false) =>
    void navigate({ search: next, replace })
  const { paper, chat: isChatOpen, ...rest } = search
  const pick = (paper: string | null) =>
    change(
      { ...rest, ...(isChatOpen && { chat: true }), ...(paper && { paper }) },
      true, // or Back would go through every paper that was looked at
    )

  if (isMissing(contents.error)) {
    return (
      <Message title="There is nothing here">
        This collection doesn’t exist, or it isn’t yours.
      </Message>
    )
  }
  return (
    <div className="flex h-dvh flex-col">
      <title>{`${name} | Paperstack`}</title>
      <Header
        name={name}
        papers={papers}
        tab={tab}
        isChatOpen={isChatOpen === true}
        onTab={(next) => {
          const { tab: old, chat, ...same } = search
          // On a narrow screen, the chat lies over what the tab shows.
          const others = isWide && chat ? { ...same, chat } : same
          change(next === 'papers' ? others : { ...others, tab: next })
        }}
        onChat={() => {
          const { chat: old, ...others } = search
          change(isChatOpen ? others : { ...others, chat: true }, true)
        }}
      />
      <div className="relative flex min-h-0 flex-1">
        <main
          id="main"
          data-scroll-restoration-id="collection"
          className={`flex min-w-0 flex-1 flex-col gap-5 overflow-y-auto px-4 pt-6 sm:px-8 ${tab === 'papers' ? 'pb-28' : 'pb-6'}`}
        >
          {tab === 'papers' ? (
            <PaperBrowser
              search={search}
              onSearch={(next, options) =>
                change(
                  { ...next, ...(isChatOpen && { chat: true }), ...(paper && { paper }) },
                  options?.replace,
                )
              }
              collection={{ id, name }}
              actions={info && <CollectionButtons collection={info} />}
            />
          ) : contents.isError ? (
            <div className="flex flex-col items-start gap-3">
              <Problem>{messageOf(contents.error)}</Problem>
              <Button onClick={() => void contents.refetch()}>Try again</Button>
            </div>
          ) : !papers ? (
            <p role="status">Getting the papers</p>
          ) : papers.length === 0 ? (
            <p className="text-[0.9375rem]">
              There is nothing here before the collection has papers.
            </p>
          ) : (
            <>
              {tab === 'compare' && <CompareTab id={id} papers={papers} />}
              {tab === 'map' && <MapTab id={id} papers={papers} picked={paper} onPick={pick} />}
              {tab === 'insights' && (
                <InsightsTab id={id} papers={papers} picked={paper} onPick={pick} />
              )}
            </>
          )}
        </main>
        {isChatOpen && (
          <SidePanel label="Chat with these papers">
            <ChatPanel chat={chat} papers={papers ?? []} />
          </SidePanel>
        )}
      </div>
    </div>
  )
}

type HeaderProps = {
  name: string
  papers: Paper[] | undefined
  tab: Tab
  isChatOpen: boolean
  onTab: (tab: Tab) => void
  onChat: () => void
}

function Header({ name, papers, tab, isChatOpen, onTab, onChat }: HeaderProps) {
  const [isExporting, setIsExporting] = useState(false)
  const otherTheme = useTheme() === 'dark' ? 'light' : 'dark'
  return (
    <header className="focus-on-dark flex flex-col gap-3 bg-chrome px-4 pt-3 text-on-chrome sm:px-8">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-2 sm:gap-x-4">
        <div className="min-w-0 flex-[1_1_20rem]">
          <Link
            to="/"
            search={lookOf}
            className="inline-flex min-h-8 items-center text-on-chrome-soft underline-offset-3 hover:underline"
          >
            Library
          </Link>
          <h1 className="page-title wrap-break-word">{name}</h1>
        </div>
        <span role="status" className="mt-1 font-mono text-[0.9375rem]">
          {papers && countOf(papers.length, 'paper')}
        </span>
        <div className="flex items-center gap-1">
          <HeaderButton
            aria-label={`Switch to ${otherTheme}`}
            onClick={() => setTheme(otherTheme)}
          >
            <ThemeIcon />
          </HeaderButton>
          <HeaderButton disabled={!papers?.length} onClick={() => setIsExporting(true)}>
            Export
          </HeaderButton>
          <button
            type="button"
            aria-pressed={isChatOpen}
            onClick={onChat}
            className="ml-1 min-h-11 rounded-card border border-on-chrome-soft px-3 font-semibold sm:px-4 hover:bg-chrome-raised aria-pressed:bg-stock aria-pressed:text-ink"
          >
            Ask these papers
          </button>
        </div>
      </div>
      <div role="group" aria-label="Views" className="flex gap-1 overflow-x-auto">
        {TABS.map((id) => (
          <button
            key={id}
            type="button"
            aria-pressed={tab === id}
            onClick={() => onTab(id)}
            className="min-h-11 rounded-t-sm bg-chrome-raised px-5.5 text-[0.9375rem] font-medium -outline-offset-2! hover:brightness-110 aria-pressed:bg-ground aria-pressed:text-ink aria-pressed:hover:brightness-100 max-sm:flex-1 max-sm:px-2"
          >
            {TAB_NAMES[id]}
          </button>
        ))}
      </div>
      {isExporting && papers && (
        <ExportDialog name={name} papers={papers} onClose={() => setIsExporting(false)} />
      )}
    </header>
  )
}

type HeaderButtonProps = {
  'aria-label'?: string
  disabled?: boolean
  onClick: () => void
  children: ReactNode
}

function HeaderButton(props: HeaderButtonProps) {
  return (
    <button
      type="button"
      className="min-h-11 min-w-11 rounded-card px-3 hover:bg-chrome-raised"
      {...props}
    />
  )
}

function CollectionButtons({ collection }: { collection: CollectionInfo }) {
  const navigate = collectionRoute.useNavigate()
  const [open, setOpen] = useState<'change' | 'delete' | null>(null)
  const close = () => setOpen(null)
  return (
    <>
      <Button look="quiet" onClick={() => setOpen('change')}>
        Change
      </Button>
      <Button look="quiet" onClick={() => setOpen('delete')}>
        Delete collection
      </Button>
      {open === 'change' && <CollectionDialog collection={collection} onClose={close} />}
      {open === 'delete' && (
        <DeleteCollectionDialog
          collection={collection}
          onClose={close}
          onDeleted={() => void navigate({ to: '/', replace: true })}
        />
      )}
    </>
  )
}
