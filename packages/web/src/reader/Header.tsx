import { Link, useRouter } from '@tanstack/react-router'
import type { Paper } from 'api-client'
import type { ReactNode } from 'react'
import { usePanel } from '@/reader/panel'
import type { Panel } from '@/reader/search'
import { setTheme, useTheme } from '@/theme'
import { BackIcon, ThemeIcon } from '@/ui/icons'

const square = 'grid size-11 shrink-0 place-items-center rounded-card hover:bg-chrome-raised'

export function Header({ paper, notes }: { paper: Paper; notes?: number | undefined }) {
  const router = useRouter()
  const otherTheme = useTheme() === 'dark' ? 'light' : 'dark'
  return (
    <header className="focus-on-dark flex min-h-14 flex-wrap items-center gap-x-3 gap-y-1 bg-chrome px-3 py-1.5 text-on-chrome">
      <title>{`${paper.title} – Paperstack`}</title>
      <Link
        to="/"
        aria-label="Back to library"
        onClick={(event) => {
          // Back to where they came from, with its search and scroll position.
          if (!router.history.canGoBack() || event.metaKey || event.ctrlKey) return
          event.preventDefault()
          router.history.back()
        }}
        className={square}
      >
        <BackIcon />
      </Link>
      <div className="min-w-0 flex-[1_1_10rem]">
        <h1
          title={paper.title}
          className="truncate font-serif text-lg leading-tight font-medium"
        >
          {paper.title}
        </h1>
        <p className="font-mono text-[0.8125rem] text-on-chrome-soft">{paper.key}</p>
      </div>
      <div role="group" aria-label="Side panel" className="flex gap-0.5">
        <Tab panel="notes">Notes {notes}</Tab>
      </div>
      <button
        type="button"
        aria-label={`Switch to ${otherTheme}`}
        onClick={() => setTheme(otherTheme)}
        className={square}
      >
        <ThemeIcon />
      </button>
    </header>
  )
}

function Tab({ panel, children }: { panel: Panel; children: ReactNode }) {
  const [open, setOpen] = usePanel()
  const isOpen = open === panel
  return (
    <button
      type="button"
      aria-pressed={isOpen}
      onClick={() => setOpen(isOpen ? 'none' : panel)}
      className="h-11 rounded-card px-3.5 font-medium hover:bg-chrome-raised aria-pressed:bg-stock aria-pressed:text-ink"
    >
      {children}
    </button>
  )
}
