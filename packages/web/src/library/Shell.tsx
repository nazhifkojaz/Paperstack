import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, Outlet, useRouterState } from '@tanstack/react-router'
import { type CollectionInfo, signOut } from 'api-client'
import { type ReactNode, useEffect, useRef, useState } from 'react'
import { ask } from '@/api'
import { CollectionDialog } from '@/library/CollectionDialog'
import { asTree } from '@/library/collections'
import { lookOf, type PaperSearch } from '@/library/search'
import { creditsQuery, libraryQuery, meQuery } from '@/queries'
import { DeletionNotice } from '@/settings/DeletionSection'
import { setTheme, useTheme } from '@/theme'
import { useModal } from '@/ui/Dialog'
import { MenuIcon, PlusIcon } from '@/ui/icons'

/** What surrounds the library: a rail with the collections, or a bar with a menu on
 *  narrow screens. */
export function Shell() {
  return (
    <div className="lg:grid lg:grid-cols-[17rem_minmax(0,1fr)]">
      <a
        href="#main"
        className="card sr-only z-20 p-3 focus:not-sr-only focus:absolute focus:top-2 focus:left-2"
      >
        Skip to your papers
      </a>
      <div className="focus-on-dark sticky top-0 hidden h-dvh bg-chrome text-on-chrome lg:block">
        <Rail />
      </div>
      <TopBar />
      <div className="min-w-0">
        <DeletionNotice />
        <Outlet />
      </div>
    </div>
  )
}

function TopBar() {
  const [isOpen, setIsOpen] = useState(false)
  return (
    <header className="focus-on-dark flex items-center justify-between bg-chrome px-4 py-2 text-on-chrome lg:hidden">
      <Wordmark />
      <button
        type="button"
        onClick={() => setIsOpen(true)}
        className="flex min-h-11 items-center gap-2 rounded-card px-3 hover:bg-chrome-raised"
      >
        <MenuIcon /> Menu
      </button>
      {isOpen && <Menu onClose={() => setIsOpen(false)} />}
    </header>
  )
}

function Menu({ onClose }: { onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  const address = useRouterState({ select: (state) => state.location.href })
  const [openedAt] = useState(address)
  const hasLeft = address !== openedAt

  useModal(ref)
  useEffect(() => {
    if (hasLeft) onClose()
  }, [hasLeft, onClose])

  return (
    <dialog
      ref={ref}
      aria-label="Menu"
      onCancel={(event) => {
        // Not when it comes from a dialog that was opened from here.
        if (event.target === event.currentTarget) onClose()
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose()
      }}
      className="m-0 h-dvh max-h-none w-72 max-w-[85vw] bg-chrome text-on-chrome backdrop:bg-black/45"
    >
      <Rail />
    </dialog>
  )
}

function Wordmark() {
  return (
    <Link to="/" className="font-serif text-[1.75rem] leading-none tracking-[-0.02em]">
      Paperstack
    </Link>
  )
}

function Rail() {
  const library = useQuery(libraryQuery).data
  const isAdmin = useQuery(meQuery).data?.role === 'admin'
  const [isNaming, setIsNaming] = useState(false)

  return (
    <nav
      aria-label="Library"
      className="flex h-full scheme-dark flex-col gap-6 overflow-y-auto px-4 py-6 [scrollbar-width:thin]"
    >
      <div className="px-3">
        <Wordmark />
      </div>

      <div className="flex flex-col gap-0.5">
        <Shelf name="All papers" count={library?.papers} />
        <Shelf name="Reading now" count={library?.reading} show="reading" />
        <Shelf name="Not in a collection" count={library?.unfiled} show="unfiled" />
      </div>

      <div className="flex flex-col gap-0.5">
        <div className="flex items-center justify-between pl-3">
          <h2 className="text-[0.8125rem] font-medium text-on-chrome-soft">Collections</h2>
          <button
            type="button"
            aria-label="New collection"
            onClick={() => setIsNaming(true)}
            className="grid size-11 place-items-center rounded-card hover:bg-chrome-raised"
          >
            <PlusIcon />
          </button>
        </div>
        {library &&
          asTree(library.collections).map((row) => <CollectionShelf key={row.id} {...row} />)}
        {library?.collections.length === 0 && (
          <p className="px-3 text-on-chrome-soft">
            Group papers by project, course or chapter.
          </p>
        )}
      </div>

      <div className="mt-auto flex flex-col border-t border-chrome-raised pt-4">
        <Credits />
        <Link to="/settings" className="rail-link">
          Settings
        </Link>
        {isAdmin && (
          <Link to="/admin/dashboard" className="rail-link">
            Admin
          </Link>
        )}
        <ThemeButton />
        <Account />
      </div>
      {isNaming && <CollectionDialog onClose={() => setIsNaming(false)} />}
    </nav>
  )
}

type ShelfProps = { name: string; count: number | undefined } & Pick<PaperSearch, 'show'>

function Shelf({ name, count, show }: ShelfProps) {
  // "Unread" and so on narrow down all papers.
  const isHere = useRouterState({
    select: ({ location: { pathname, search } }) =>
      pathname === '/' &&
      (show === search.show ||
        (!show && search.show !== 'reading' && search.show !== 'unfiled')),
  })
  return (
    <Link
      to="/"
      search={(search: PaperSearch) => ({ ...lookOf(search), ...(show && { show }) })}
      aria-current={isHere ? 'page' : undefined}
      className="rail-link"
    >
      <ShelfLabel name={name} count={count} />
    </Link>
  )
}

function CollectionShelf({ id, name, papers, depth }: CollectionInfo & { depth: number }) {
  return (
    <Link
      to="/collections/$collectionId"
      params={{ collectionId: id }}
      search={lookOf}
      style={{ paddingLeft: `${0.75 + Math.min(depth, 4)}rem` }}
      className="rail-link"
    >
      <ShelfLabel name={name} count={papers} />
    </Link>
  )
}

function ShelfLabel({ name, count }: { name: string; count: number | undefined }) {
  return (
    <>
      <span className="min-w-0 wrap-break-word">{name}</span>
      <span className="font-mono font-normal">{count}</span>
    </>
  )
}

function Credits() {
  const credits = useQuery(creditsQuery).data
  if (!credits || credits.credits_total < 0) return null
  const { credits_remaining: left, credits_total: total } = credits
  const share = total > 0 ? Math.max(0, Math.min(1, left / total)) : 0
  return (
    <div className="flex flex-col gap-3 px-3 pb-3">
      <RailLine label="Daily credits">
        {Math.max(0, Math.floor(left))} of {total} left
      </RailLine>
      <div aria-hidden className="h-1 bg-chrome-raised">
        <div className="h-1 bg-on-chrome" style={{ width: `${share * 100}%` }} />
      </div>
    </div>
  )
}

function RailLine({ label, children }: { label: string; children: ReactNode }) {
  return (
    <p className="flex justify-between gap-2 text-[0.8125rem] whitespace-nowrap">
      <span>{label}</span>
      <span className="font-mono">{children}</span>
    </p>
  )
}

const railButton =
  'flex min-h-11 items-center rounded-card px-3 text-left hover:bg-chrome-raised'

function ThemeButton() {
  const other = useTheme() === 'dark' ? 'light' : 'dark'
  return (
    <button type="button" onClick={() => setTheme(other)} className={railButton}>
      Switch to {other}
    </button>
  )
}

function Account() {
  const me = useQuery(meQuery).data
  const queryClient = useQueryClient()
  const leave = useMutation({
    mutationFn: () => ask(signOut()),
    onSuccess: () => {
      // A full page load leaves nothing of this account in memory.
      queryClient.clear()
      window.location.assign('/login')
    },
  })
  return (
    <div className="flex items-center justify-between gap-2">
      <span className="min-w-0 truncate pl-3 font-mono text-on-chrome-soft">
        @{me?.username}
      </span>
      <button
        type="button"
        disabled={leave.isPending}
        onClick={() => leave.mutate()}
        className={`${railButton} shrink-0`}
      >
        {leave.isError ? 'Try signing out again' : 'Sign out'}
      </button>
    </div>
  )
}
