import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import type { CollectionInfo } from 'api-client'
import { useEffect, useState } from 'react'
import { messageOf } from '@/api'
import { AddedItems, AddPanel, DropAnywhere } from '@/library/AddPanel'
import { type Adding, useAdding } from '@/library/adding'
import { CollectionDialog, DeleteCollectionDialog } from '@/library/CollectionDialog'
import { LoadingCards, PaperCards } from '@/library/PaperCards'
import { PaperTable } from '@/library/PaperTable'
import { isChanging, PAGE_SIZE, papersQuery } from '@/library/papers'
import { Passages } from '@/library/Passages'
import { SearchBox } from '@/library/SearchBox'
import type { LibrarySearch } from '@/library/search'
import { SelectionBar } from '@/library/SelectionBar'
import { useSelection } from '@/library/selection'
import { creditsQuery, libraryQuery } from '@/queries'
import { libraryRoute } from '@/router'
import { Button } from '@/ui/Button'
import { ChooseFiles } from '@/ui/ChooseFiles'
import { Problem } from '@/ui/Field'

export function LibraryPage() {
  const search = libraryRoute.useSearch()
  const navigate = libraryRoute.useNavigate()
  const queryClient = useQueryClient()
  const library = useQuery(libraryQuery).data
  const result = useInfiniteQuery(papersQuery(search))
  const selection = useSelection()
  const adding = useAdding(search.collection)
  const [isPanelOpen, setIsPanelOpen] = useState(false)

  const papers = result.data?.pages.flatMap((page) => page.papers) ?? []
  const total = result.data?.pages.at(-1)?.total ?? 0
  const collection = library?.collections.find(({ id }) => id === search.collection)
  const isEmptyLibrary = library?.papers === 0 && papers.length === 0

  // Summaries cost credits, and are written in the background.
  const isBusy = papers.some(isChanging)
  useEffect(() => {
    if (!isBusy) return
    return () => void queryClient.invalidateQueries({ queryKey: creditsQuery.queryKey })
  }, [isBusy, queryClient])

  const change = (next: LibrarySearch) => void navigate({ search: next })

  return (
    <main id="main" className="flex min-w-0 flex-col gap-6 px-4 pt-6 pb-28 sm:px-8">
      <title>{`${headingOf(search, collection)} | Paperstack`}</title>
      <div className="flex flex-wrap items-center gap-3">
        <SearchBox />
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

      {isEmptyLibrary && !search.collection ? (
        <EmptyLibrary adding={adding} onUseLink={() => setIsPanelOpen(true)} />
      ) : (
        <>
          <Heading
            search={search}
            collection={collection}
            total={result.data ? total : null}
            onChange={change}
          />
          {search.q && <Passages q={search.q} collection={search.collection} />}

          {result.isPending && <LoadingCards />}
          {result.isError && (
            <div className="flex flex-col items-start gap-3">
              <Problem>{messageOf(result.error)}</Problem>
              <Button onClick={() => void result.refetch()}>Try again</Button>
            </div>
          )}
          {result.isSuccess && papers.length === 0 && (
            <p className="max-w-prose text-[0.9375rem]">{nothingHere(search, collection)}</p>
          )}
          {papers.length > 0 &&
            (search.view === 'list' ? (
              <PaperTable
                papers={papers}
                selection={selection}
                order={search}
                onOrder={({ sort, reverse }) => change(sorted(search, sort, reverse))}
              />
            ) : (
              <PaperCards papers={papers} selection={selection} />
            ))}
          {result.hasNextPage && (
            <Button
              className="self-center"
              disabled={result.isFetchingNextPage}
              onClick={() => void result.fetchNextPage()}
            >
              Show the next {Math.min(PAGE_SIZE, total - papers.length)} of {total}
            </Button>
          )}
        </>
      )}
      {/* Only there while something is selected, so that no dialog stays open. */}
      {selection.papers.length > 0 && <SelectionBar selection={selection} shown={papers} />}
    </main>
  )
}

function headingOf({ q, show }: LibrarySearch, collection?: CollectionInfo): string {
  if (q) return 'Results'
  if (collection) return collection.name
  if (show === 'reading') return 'Reading now'
  if (show === 'unfiled') return 'Not in a collection'
  return 'All papers'
}

function nothingHere({ q, show, collection: id }: LibrarySearch, collection?: CollectionInfo) {
  if (q) {
    return 'No title or author matches that. Papers that are still being read for search can’t be found by their text yet.'
  }
  if (id && !collection) return 'This collection doesn’t exist any more.'
  if (show === 'reading') return 'Papers you have started but not finished appear here.'
  if (show === 'unfiled') return 'Every paper is in a collection.'
  if (show) return 'No paper here matches this filter.'
  return 'No papers in this collection yet. Drop PDFs here, or select papers in your library and choose “Add to collection”.'
}

function sorted(
  { sort: oldSort, reverse: oldReverse, ...others }: LibrarySearch,
  sort?: LibrarySearch['sort'],
  reverse?: true,
): LibrarySearch {
  return { ...others, ...(sort && { sort }), ...(reverse && { reverse }) }
}

type HeadingProps = {
  search: LibrarySearch
  collection: CollectionInfo | undefined
  /** Null while we don't know it. */
  total: number | null
  onChange: (search: LibrarySearch) => void
}

function Heading({ search, collection, total, onChange }: HeadingProps) {
  const { q, show, sort, view } = search
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-3.5">
          <h1 className="page-title min-w-0 wrap-break-word">{headingOf(search, collection)}</h1>
          <span role="status" className="font-mono text-[0.9375rem]">
            {total !== null && (q ? `${total} by title or author` : total)}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {collection && !q && (
            <CollectionButtons
              collection={collection}
              onDeleted={() => onChange(view ? { view } : {})}
            />
          )}
          <label className="flex items-center gap-2">
            Sort
            <select
              value={sort ?? 'added'}
              onChange={(event) => {
                const next = SORTS.find(({ id }) => id === event.target.value)?.id
                onChange(sorted(search, next === 'added' ? undefined : next))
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
          <ViewSwitch search={search} onChange={onChange} />
        </div>
      </div>
      {show !== 'unfiled' && (
        <div role="group" aria-label="Filter" className="flex flex-wrap gap-2">
          {FILTERS.map(({ id, name }) => (
            <button
              key={name}
              type="button"
              aria-pressed={show === id}
              onClick={() => {
                const { show: old, ...others } = search
                onChange(id ? { ...others, show: id } : others)
              }}
              className="min-h-11 rounded-card border border-soft px-3.5 hover:bg-stock aria-pressed:border-ink aria-pressed:bg-ink aria-pressed:text-stock"
            >
              {name}
            </button>
          ))}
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

function ViewSwitch({ search, onChange }: Pick<HeadingProps, 'search' | 'onChange'>) {
  const { view, ...others } = search
  const look = 'h-10.5 px-3.5 aria-pressed:bg-ink aria-pressed:font-medium aria-pressed:text-stock'
  return (
    <div role="group" aria-label="View" className="flex rounded-card border border-soft">
      <button
        type="button"
        aria-pressed={view !== 'list'}
        onClick={() => onChange(others)}
        className={look}
      >
        Cards
      </button>
      <button
        type="button"
        aria-pressed={view === 'list'}
        onClick={() => onChange({ ...others, view: 'list' })}
        className={look}
      >
        List
      </button>
    </div>
  )
}

type CollectionButtonsProps = { collection: CollectionInfo; onDeleted: () => void }

function CollectionButtons({ collection, onDeleted }: CollectionButtonsProps) {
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
        <DeleteCollectionDialog collection={collection} onClose={close} onDeleted={onDeleted} />
      )}
    </>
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
