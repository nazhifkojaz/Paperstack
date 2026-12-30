import type { HighlightColor, Paper } from 'api-client'
import { type ComponentProps, type ReactNode, useEffect, useRef, useState } from 'react'
import type { Marker } from '@/reader/Desk'
import { markColor } from '@/reader/highlights'
import type { PaperView } from '@/reader/pdf/PaperView'
import { useView } from '@/reader/view'
import { BackIcon, MinusIcon, OutlineIcon, PlusIcon, TurnIcon } from '@/ui/icons'

type Props = {
  paper: Paper
  view: PaperView | null
  colors: HighlightColor[]
  marker: Marker
  onMarker: (marker: Marker) => void
  /** Null if the paper has none, or it is on the screen already. */
  outline: { isOpen: boolean; onToggle: () => void } | null
}

export function Toolbar({ paper, view, colors, marker, onMarker, outline }: Props) {
  return (
    <>
      <div
        role="toolbar"
        aria-label="Page tools"
        className="flex min-h-14 flex-wrap items-center gap-x-1.5 gap-y-0.5 border-b border-rule px-4 py-1.5"
      >
        {view && (
          <>
            {outline && (
              <Tool
                aria-label="Outline"
                title="Outline"
                aria-expanded={outline.isOpen}
                onClick={outline.onToggle}
              >
                <OutlineIcon />
              </Tool>
            )}
            <PageField view={view} />
            <ZoomButtons view={view} />
            <Tool
              aria-label="Turn the pages"
              title="Turn the pages"
              onClick={() => view.turn()}
            >
              <TurnIcon />
            </Tool>
            <Tool
              aria-pressed={marker.isOn}
              onClick={() => onMarker({ ...marker, isOn: !marker.isOn })}
            >
              <Swatch color={marker.color} className="size-3.5" />
              Marker
            </Tool>
            <a
              href={`/v1/pdfs/${paper.id}/export-annotated`}
              download={`${paper.key ?? 'paper'}.pdf`}
              title="Download the PDF with its highlights"
              className={toolClass}
            >
              Export
            </a>
            {/* Last, so that it gets a line of its own where there isn't enough room. */}
            <FindField view={view} />
          </>
        )}
      </div>
      {marker.isOn && <MarkerBar colors={colors} marker={marker} onMarker={onMarker} />}
    </>
  )
}

const toolClass =
  'inline-flex h-11 min-w-11 items-center justify-center gap-2 rounded-card px-2.5 font-medium hover:bg-stock-raised aria-pressed:bg-ink aria-pressed:text-stock aria-expanded:bg-ink aria-expanded:text-stock'

function Tool(props: ComponentProps<'button'>) {
  return <button type="button" className={toolClass} {...props} />
}

export function Swatch({ color, className }: { color: Marker['color']; className: string }) {
  return (
    <span
      aria-hidden
      className={`shrink-0 ${className}`}
      style={{ background: markColor(color) }}
    />
  )
}

function PageField({ view }: { view: PaperView }) {
  const page = useView(view, (state) => state.page)
  const [typed, setTyped] = useState<string | null>(null)
  const go = () => {
    const wanted = Number(typed)
    if (typed && Number.isInteger(wanted) && wanted > 0) {
      view.leave()
      view.show({ page: wanted })
    }
    setTyped(null)
  }
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault()
        go()
      }}
    >
      <label className="flex items-center gap-1.5 font-mono text-[0.9375rem] whitespace-nowrap">
        <input
          aria-label="Page"
          inputMode="numeric"
          autoComplete="off"
          value={typed ?? page}
          onFocus={(event) => event.target.select()}
          onChange={(event) => setTyped(event.target.value)}
          onBlur={() => setTyped(null)}
          className="h-11 w-10 border-b border-soft bg-transparent text-center"
        />
        of {view.pageCount}
      </label>
    </form>
  )
}

function ZoomButtons({ view }: { view: PaperView }) {
  const percent = useView(view, ({ scale }) => Math.round(scale * 100))
  return (
    <div role="group" aria-label="Zoom" className="flex">
      <Tool aria-label="Zoom out" onClick={() => view.zoomOut()}>
        <MinusIcon />
      </Tool>
      <Tool
        aria-label={`Fit to width, now ${percent}%`}
        onClick={() => view.zoom('page-width')}
      >
        <span className="min-w-10 font-mono text-[0.9375rem] font-normal">{percent}%</span>
      </Tool>
      <Tool aria-label="Zoom in" onClick={() => view.zoomIn()}>
        <PlusIcon />
      </Tool>
    </div>
  )
}

const SHORTEST_FIND = 2

function FindField({ view }: { view: PaperView }) {
  const input = useRef<HTMLInputElement>(null)
  const [words, setWords] = useState('')
  const { current, total } = useView(view, ({ matches }) => matches)
  const isFinding = words.trim().length >= SHORTEST_FIND

  useEffect(() => {
    // The browser's own search only sees the few pages that are drawn. A second
    // Ctrl+F still opens it.
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key.toLowerCase() !== 'f' || !(event.ctrlKey || event.metaKey)) return
      if (event.shiftKey || event.altKey || document.activeElement === input.current) return
      event.preventDefault()
      input.current?.focus()
      input.current?.select()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  const find = (text: string) => {
    setWords(text)
    view.find(text.trim().length >= SHORTEST_FIND ? text.trim() : '')
  }
  return (
    <form
      role="search"
      onSubmit={(event) => {
        event.preventDefault()
        if (isFinding) view.find(words.trim(), 'next')
      }}
      className="flex min-w-0 flex-[1_1_11rem] items-center border-b border-soft"
    >
      <input
        ref={input}
        type="search"
        aria-label="Find in this paper"
        placeholder="Find in paper"
        value={words}
        onChange={(event) => find(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Escape') find('')
          if (event.key === 'Enter' && event.shiftKey && isFinding) {
            event.preventDefault()
            view.find(words.trim(), 'previous')
          }
        }}
        className="h-[2.6875rem] min-w-0 flex-1 bg-transparent px-1 placeholder:text-soft"
      />
      <span role="status" className="px-1 font-mono whitespace-nowrap">
        {isFinding && (total ? `${current} of ${total}` : 'none')}
      </span>
      {isFinding && total > 1 && (
        <>
          <FindStep label="Previous match" onClick={() => view.find(words.trim(), 'previous')}>
            <span className="rotate-90">
              <BackIcon />
            </span>
          </FindStep>
          <FindStep label="Next match" onClick={() => view.find(words.trim(), 'next')}>
            <span className="-rotate-90">
              <BackIcon />
            </span>
          </FindStep>
        </>
      )}
    </form>
  )
}

type FindStepProps = { label: string; onClick: () => void; children: ReactNode }

function FindStep({ label, onClick, children }: FindStepProps) {
  return (
    <button
      type="button"
      aria-label={label}
      onClick={onClick}
      className="grid h-11 w-9 place-items-center rounded-card hover:bg-stock-raised"
    >
      {children}
    </button>
  )
}

function MarkerBar({ colors, marker, onMarker }: Omit<Props, 'paper' | 'view' | 'outline'>) {
  const label = colors.find(({ color }) => color === marker.color)?.label
  const isBox = marker.draws === 'box'
  return (
    <div
      role="group"
      aria-label="Marker"
      className="flex flex-wrap items-center gap-0.5 border-b border-rule bg-stock px-4 py-1"
    >
      <span className="mr-3">
        {isBox ? 'Draw a box for' : 'Mark text as'}{' '}
        <strong className="font-semibold">{label}</strong>
      </span>
      {colors.map(({ color, label }) => (
        <ColorButton
          key={color}
          color={color}
          label={label}
          isChosen={color === marker.color}
          onClick={() => onMarker({ ...marker, color })}
        />
      ))}
      <Tool
        aria-pressed={isBox}
        onClick={() => onMarker({ ...marker, draws: isBox ? 'text' : 'box' })}
      >
        Box
      </Tool>
    </div>
  )
}

type ColorButtonProps = {
  color: Marker['color']
  label: string
  isChosen?: boolean
  onClick: () => void
}

export function ColorButton({ color, label, isChosen, onClick }: ColorButtonProps) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      aria-pressed={isChosen}
      onClick={onClick}
      className="grid h-11 min-w-9 flex-[0_1_2.75rem] place-items-center rounded-card hover:bg-stock-raised aria-pressed:bg-ink"
    >
      <Swatch color={color} className="size-6" />
    </button>
  )
}
