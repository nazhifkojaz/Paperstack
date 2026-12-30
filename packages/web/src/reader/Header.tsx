import { Link, useRouter } from '@tanstack/react-router'
import type { Paper } from 'api-client'
import type { ReactNode } from 'react'
import type { AutoHighlighting } from '@/reader/autoHighlight'
import { usePanel } from '@/reader/panel'
import type { Tab as TabName } from '@/reader/search'
import { setTheme, useTheme } from '@/theme'
import { BackIcon, ThemeIcon } from '@/ui/icons'

const square = 'grid size-11 shrink-0 place-items-center rounded-card hover:bg-chrome-raised'

type Props = {
  paper: Paper
  notes?: number | undefined
  auto?: AutoHighlighting | undefined
}

export function Header({ paper, notes, auto }: Props) {
  const router = useRouter()
  const otherTheme = useTheme() === 'dark' ? 'light' : 'dark'
  return (
    <header className="focus-on-dark flex min-h-14 flex-wrap items-center gap-x-3 gap-y-1 bg-chrome px-3 py-1.5 text-on-chrome">
      <title>{`${paper.title} | Paperstack`}</title>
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
      {auto?.running && <Progress auto={auto} />}
      {/* On a phone, these are a row of their own, below the title. */}
      <div
        role="group"
        aria-label="Side panel"
        className="flex gap-0.5 max-sm:order-1 max-sm:w-full"
      >
        <Tab panel="notes">Notes {notes}</Tab>
        <Tab panel="chat">Chat</Tab>
        <Tab panel="summary">Summary</Tab>
        <Tab panel="citation">Citation</Tab>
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

function Progress({ auto: { running, cancel } }: { auto: AutoHighlighting }) {
  if (!running) return null
  const share = running.progress_pct ?? 0
  return (
    <div className="flex items-center gap-3 rounded-card bg-chrome-raised pl-3.5 max-sm:order-2">
      <div role="status" className="flex flex-col gap-1">
        <span className="text-[0.8125rem]">Auto-highlighting{share > 0 && `, ${share}%`}</span>
        <span aria-hidden className="h-[3px] bg-chrome">
          <span className="block h-[3px] bg-on-chrome" style={{ width: `${share}%` }} />
        </span>
      </div>
      <button
        type="button"
        disabled={cancel.isPending}
        onClick={() => cancel.mutate(running.id)}
        className="h-11 rounded-card px-3.5 font-semibold hover:bg-chrome"
      >
        Stop
      </button>
    </div>
  )
}

function Tab({ panel, children }: { panel: TabName; children: ReactNode }) {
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
