import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useEffect, useRef, useState } from 'react'
import { messageOf } from '@/api'
import { AddedItems, AddPanel, DropAnywhere } from '@/library/AddPanel'
import { type Adding, useAdding } from '@/library/adding'
import { LoadingCards, PaperCards } from '@/library/PaperCards'
import { PaperTable } from '@/library/PaperTable'
import { isChanging, PAGE_SIZE, papersQuery } from '@/library/papers'
import { Passages, ToPassages } from '@/library/Passages'
import { SearchBox } from '@/library/SearchBox'
import type { PaperSearch } from '@/library/search'
import { SelectionBar } from '@/library/SelectionBar'
import { useSelection } from '@/library/selection'
import { creditsQuery, libraryQuery } from '@/queries'
import { Button } from '@/ui/Button'
import { ChooseFiles } from '@/ui/ChooseFiles'
import { Problem } from '@/ui/Field'

type OnSearch = (search: PaperSearch, options?: { replace: boolean }) => void

type Props = {
  search: PaperSearch
  onSearch: OnSearch
  /** Only the papers of this one, instead of the whole library. */
  collection?: { id: string; name: string }
  /** Left out where the page has one already. */
  heading?: string
  /** What else can be done here. */
  actions?: ReactNode
}

/** Papers to look through, choose from and add to. */
export function PaperBrowser({ search, onSearch, collection, heading, actions }: Props) {
  const queryClient = useQueryClient()
  const library = useQuery(libraryQuery).data
  const result = useInfiniteQuery(papersQuery(search, collection?.id))
  const selection = useSelection()
  const adding = useAdding(collection?.id)
  const [isPanelOpen, setIsPanelOpen] = useState(false)

  const papers = result.data?.pages.flatMap((page) => page.papers) ?? []
  const total = result.data?.pages.at(-1)?.total ?? 0
  const isEmptyLibrary = library?.papers === 0 && papers.length === 0

  // The button for more papers goes away with the last ones. The first new one gets
  // its focus.
  const shownBefore = useRef<number | null>(null)
  useEffect(() => {
    const at = shownBefore.current
    if (at === null || papers.length <= at) return
    shownBefore.current = null
    const links = document.querySelectorAll<HTMLElement>('main [data-paper]')
    links[at]?.focus({ preventScroll: true })
  }, [papers.length])

  // Summaries cost credits, and are written in the background.
  const isBusy = papers.some(isChanging)
  useEffect(() => {
    if (!isBusy) return
    return () => void queryClient.invalidateQueries({ queryKey: creditsQuery.queryKey })
  }, [isBusy, queryClient])

  return (
    <>
      <div className="flex flex-wrap items-center gap-3">
        <SearchBox
          q={search.q ?? ''}
          label="Search titles, authors and full text"
          placeholder={`Search titles, authors and the full text of ${collection ? 'this collection' : 'every paper'}`}
          onSearch={(q, options) => {
            const { q: old, ...others } = search
            onSearch(q ? { ...others, q } : others, options)
          }}
        />
        <Button
          look="solid"
          className="h-12 px-5"
          aria-expanded={isPanelOpen}
          onClick={() => setIsPanelOpen(!isPanelOpen)}
        >
          Add a paper
        </Button>
      </div>
      {isPanelOpen && <AddPanel adding={adding} />}
      <AddedItems adding={adding} />
      <DropAnywhere
        onDrop={adding.addFiles}
        target={collection ? `“${collection.name}”` : 'your library'}
      />

      {isEmptyLibrary && !collection ? (
        <EmptyLibrary adding={adding} onUseLink={() => setIsPanelOpen(true)} />
      ) : (
        <>
          <Heading
            heading={heading}
            actions={actions}
            search={search}
            total={result.data ? total : null}
            isLibrary={!collection}
            toPassages={
              search.q && papers.length > 0 ? (
                <ToPassages q={search.q} collection={collection?.id} />
              ) : null
            }
            onSearch={onSearch}
          />

          {result.isPending && <LoadingCards />}
          {result.isError && (
            <div className="flex flex-col items-start gap-3">
              <Problem>{messageOf(result.error)}</Problem>
              <Button onClick={() => void result.refetch()}>Try again</Button>
            </div>
          )}
          {result.isSuccess && papers.length === 0 && (
            <p className="max-w-prose text-[0.9375rem]">{nothingHere(search)}</p>
          )}
          {papers.length > 0 &&
            (search.view === 'list' ? (
              <PaperTable
                papers={papers}
                selection={selection}
                order={search}
                onOrder={({ sort, reverse }) => onSearch(sorted(search, sort, reverse))}
              />
            ) : (
              <PaperCards papers={papers} selection={selection} />
            ))}
          {result.hasNextPage && (
            <Button
              className="self-center"
              disabled={result.isFetchingNextPage}
              onClick={() => {
                shownBefore.current = papers.length
                void result.fetchNextPage()
              }}
            >
              Show the next {Math.min(PAGE_SIZE, total - papers.length)} of {total}
            </Button>
          )}
          {/* Below the papers: who types a title wants that paper. */}
          {search.q && <Passages q={search.q} collection={collection?.id} />}
        </>
      )}
      {/* Only there while something is selected, so that no dialog stays open. */}
      {selection.papers.length > 0 && <SelectionBar selection={selection} shown={papers} />}
    </>
  )
}

function nothingHere({ q, show }: PaperSearch) {
  if (q) {
    return 'No title or author matches that. Papers that are still being read for search can’t be found by their text yet.'
  }
  if (show === 'reading') return 'Papers you have started but not finished appear here.'
  if (show === 'unfiled') return 'Every paper is in a collection.'
  if (show) return 'No paper here matches this filter.'
  return 'No papers in this collection yet. Drop PDFs here, or select papers in your library and choose “Add to collection”.'
}

function sorted(
  { sort: oldSort, reverse: oldReverse, ...others }: PaperSearch,
  sort?: PaperSearch['sort'],
  reverse?: true,
): PaperSearch {
  return { ...others, ...(sort && { sort }), ...(reverse && { reverse }) }
}

type HeadingProps = Pick<Props, 'heading' | 'actions' | 'search' | 'onSearch'> & {
  /** Null while we don't know it. */
  total: number | null
  isLibrary: boolean
  /** Leads past the papers, which can be many. */
  toPassages: ReactNode
}

function Heading(props: HeadingProps) {
  const { heading, actions, search, total, isLibrary, toPassages, onSearch } = props
  const { q, show, sort } = search
  const count = total !== null && (q ? `${total} by title or author` : total)
  const filters = show !== 'unfiled' && (
    <div role="group" aria-label="Filter" className="flex flex-wrap gap-2">
      {FILTERS.map(({ id, name }) => (
        <button
          key={name}
          type="button"
          aria-pressed={show === id}
          onClick={() => {
            const { show: old, ...others } = search
            onSearch(id ? { ...others, show: id } : others)
          }}
          className="min-h-11 rounded-card border border-soft px-3.5 hover:bg-stock aria-pressed:border-ink aria-pressed:bg-ink aria-pressed:text-stock"
        >
          {name}
        </button>
      ))}
    </div>
  )
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        {heading ? (
          <div className="flex min-w-0 flex-wrap items-baseline gap-x-3.5">
            <h1 className="page-title min-w-0 wrap-break-word">{heading}</h1>
            <span role="status" className="font-mono text-[0.9375rem]">
              {count}
            </span>
            {toPassages}
          </div>
        ) : (
          filters
        )}
        <div className="flex flex-wrap items-center gap-2">
          {actions}
          <label className="flex items-center gap-2">
            Sort
            <select
              value={sort ?? 'added'}
              onChange={(event) => {
                const next = SORTS.find(({ id }) => id === event.target.value)?.id
                onSearch(sorted(search, next === 'added' ? undefined : next))
              }}
              className="h-11 border-b border-soft bg-ground px-2 font-medium"
            >
              {SORTS.map(({ id, name }) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
            </select>
          </label>
          <ViewSwitch search={search} onSearch={onSearch} />
        </div>
      </div>
      {heading && filters}
      {!isLibrary && (q ?? show) && (
        <div className="flex min-h-11 flex-wrap items-center gap-x-3.5">
          <p role="status" className="font-mono text-[0.9375rem]">
            {count}
          </p>
          {toPassages}
        </div>
      )}
    </div>
  )
}

const SORTS = [
  { id: 'added', name: 'Recently added' },
  { id: 'read', name: 'Recently read' },
  { id: 'year', name: 'Newest first' },
  { id: 'title', name: 'Title, A to Z' },
] as const

const FILTERS = [
  { id: undefined, name: 'All' },
  { id: 'unread', name: 'Unread' },
  { id: 'reading', name: 'Reading' },
  { id: 'highlighted', name: 'Highlighted' },
  { id: 'attention', name: 'Needs attention' },
] as const

function ViewSwitch({ search, onSearch }: Pick<Props, 'search' | 'onSearch'>) {
  const { view, ...others } = search
  const look =
    'h-10.5 px-3.5 aria-pressed:bg-ink aria-pressed:font-medium aria-pressed:text-stock'
  return (
    <div role="group" aria-label="View" className="flex rounded-card border border-soft">
      <button
        type="button"
        aria-pressed={view !== 'list'}
        onClick={() => onSearch(others)}
        className={look}
      >
        Cards
      </button>
      <button
        type="button"
        aria-pressed={view === 'list'}
        onClick={() => onSearch({ ...others, view: 'list' })}
        className={look}
      >
        List
      </button>
    </div>
  )
}

function EmptyLibrary({ adding, onUseLink }: { adding: Adding; onUseLink: () => void }) {
  return (
    <section className="grid flex-1 place-items-center py-10">
      <div className="card flex w-full max-w-xl flex-col gap-3.5 px-9 pt-8 pb-7">
        <p className="flex justify-between font-mono text-soft">
          <span>your first card</span>
          <span>{new Date().getFullYear()}</span>
        </p>
        <h1 className="page-title">Drop a PDF anywhere on this page</h1>
        <p className="max-w-[44ch] text-[0.9375rem]">
          Paperstack reads it, fills in the title, authors and DOI, and makes the whole text
          searchable.
        </p>
        <div className="flex flex-wrap gap-3 border-t border-rule pt-3.5">
          <ChooseFiles multiple onFiles={adding.addFiles} look="solid">
            Choose files
          </ChooseFiles>
          <Button onClick={onUseLink}>Use a link or DOI</Button>
        </div>
      </div>
    </section>
  )
}
