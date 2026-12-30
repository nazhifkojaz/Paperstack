import type { Box, Highlight, HighlightColor, NewHighlight } from 'api-client'
import { useEffect, useEffectEvent, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import type { Marker } from '@/reader/Desk'
import type { Evidence } from '@/reader/evidence'
import { markColor } from '@/reader/highlights'
import { useBoxDrawing, useFingerMarking, useSelectedText } from '@/reader/marking'
import type { Passage, Task } from '@/reader/passage'
import { isInside, turnBox } from '@/reader/pdf/boxes'
import type { Pdf } from '@/reader/pdf/openPdf'
import { type DrawnPage, PaperView } from '@/reader/pdf/PaperView'
import type { SelectedText } from '@/reader/pdf/selection'
import { SelectionPopup } from '@/reader/SelectionPopup'
import { useView } from '@/reader/view'
import { Problem } from '@/ui/Field'

type Props = {
  pdf: Pdf
  start: number
  view: PaperView | null
  onView: (view: PaperView | null) => void
  onAdd: (highlights: Omit<NewHighlight, 'set_id'>[]) => void
  problem: string | undefined
} & Pick<
  LayerProps,
  'highlights' | 'colors' | 'marker' | 'chosen' | 'flash' | 'onFlashed' | 'onChoose' | 'onAsk'
>

export function Pages({ pdf, start, view, onView, onAdd, problem, ...layer }: Props) {
  const ref = useRef<HTMLDivElement>(null)
  const [first] = useState(start)

  useEffect(() => {
    const container = ref.current
    if (!container) return
    const view = new PaperView(container, pdf, first)
    const sizes = new ResizeObserver(() => view.fitAgain())
    sizes.observe(container)
    onView(view)
    // So that the arrow keys and the space bar move the paper right away.
    container.focus({ preventScroll: true, focusVisible: false })
    return () => {
      sizes.disconnect()
      onView(null)
      view.close()
    }
  }, [pdf, first, onView])

  return (
    <div className="relative min-h-0 flex-1">
      <div
        ref={ref}
        tabIndex={0}
        role="region"
        aria-label="Pages"
        data-marking={layer.marker.isOn ? layer.marker.draws : undefined}
        className="absolute inset-0 overflow-auto px-4 pt-6 pb-20 outline-offset-[-2px]"
      >
        <div className="pdfViewer" />
        {view && <Layer view={view} onAdd={onAdd} {...layer} />}
      </div>
      <div className="pointer-events-none absolute inset-x-0 bottom-6 flex flex-col items-center gap-2 *:pointer-events-auto">
        {problem && (
          <div className="card max-w-md p-3">
            <Problem>{problem}</Problem>
          </div>
        )}
        {view && <WayBack view={view} />}
      </div>
    </div>
  )
}

/** After following a link in the paper, such as one to its references. */
function WayBack({ view }: { view: PaperView }) {
  const from = useView(view, ({ leftFrom }) => leftFrom)
  if (!from) return null
  return (
    <button
      type="button"
      onClick={() => view.goBack()}
      className="min-h-11 rounded-card bg-ink px-4 font-medium text-stock shadow-lift hover:underline"
    >
      Back to page {from.page}
    </button>
  )
}

type LayerProps = {
  view: PaperView
  highlights: Highlight[]
  colors: HighlightColor[]
  marker: Marker
  chosen: string | null
  /** What an answer refers to, for a moment. */
  flash: (Evidence & { since: number }) | null
  onFlashed: () => void
  onAdd: Props['onAdd']
  onAsk: (how: Task | 'ask', passage: Passage) => void
  onChoose: (id: string | null) => void
}

/** What is on top of the pages: the highlights, and what is selected. */
function Layer({ view, highlights, colors, marker, chosen, flash, ...actions }: LayerProps) {
  const { onAdd, onAsk, onChoose, onFlashed } = actions
  const drawn = useView(view, (state) => state.drawn)
  const [selected, setSelected] = useState<SelectedText | null>(null)

  const mark = ({ parts }: SelectedText, color: Marker['color']) => {
    onAdd(parts.map((part) => ({ ...part, color })))
    document.getSelection()?.removeAllRanges()
    setSelected(null)
  }
  const isMarkingText = marker.isOn && marker.draws === 'text'

  useSelectedText(view, (text) => {
    if (text && isMarkingText) mark(text, marker.color)
    else setSelected(text)
  })
  useFingerMarking(view, isMarkingText)
  const box = useBoxDrawing(view, marker.isOn && marker.draws === 'box', (page, box) =>
    onAdd([{ page, boxes: [box], color: marker.color }]),
  )

  // The text lies over the highlights, so that it can be selected. That is why a
  // click has to look for the highlight below it. The notes panel has them all as
  // buttons, for the keyboard.
  useEffect(() => {
    const { container } = view
    const onClick = (event: MouseEvent) => {
      if (event.target instanceof Element && event.target.closest('a, button')) return
      if (marker.isOn || !document.getSelection()?.isCollapsed) return
      const spot = view.pointOn(event.clientX, event.clientY)
      onChoose(spot && (highlightAt(highlights, spot)?.id ?? null))
    }
    container.addEventListener('click', onClick)
    return () => container.removeEventListener('click', onClick)
  }, [view, highlights, marker.isOn, onChoose])

  return (
    <>
      {[...drawn.values()].map((page) =>
        createPortal(
          <>
            <Marks page={page} highlights={highlights} chosen={chosen} />
            {flash?.page === page.page && (
              <Flash key={flash.since} page={page} boxes={flash.boxes} onEnd={onFlashed} />
            )}
          </>,
          page.layer,
          String(page.page),
        ),
      )}
      {box && (
        <div
          className="pointer-events-none absolute border-2"
          style={{ ...box, borderColor: markColor(marker.color) }}
        />
      )}
      {selected && (
        <SelectionPopup
          view={view}
          selected={selected}
          colors={colors}
          onMark={(color) => mark(selected, color)}
          onAsk={(how) => {
            onAsk(how, { text: selected.text, page: selected.parts[0]?.page ?? 1 })
            document.getSelection()?.removeAllRanges()
          }}
          onClose={() => setSelected(null)}
        />
      )}
    </>
  )
}

function highlightAt(
  highlights: Highlight[],
  { page, point }: NonNullable<ReturnType<PaperView['pointOn']>>,
): Highlight | undefined {
  const size = ({ boxes }: Highlight) => boxes.reduce((sum, { w, h }) => sum + w * h, 0)
  return highlights
    .filter((highlight) => highlight.page === page)
    .filter(({ boxes }) => boxes.some((box) => isInside(box, point)))
    .toSorted((one, two) => size(one) - size(two))[0]
}

type MarksProps = { page: DrawnPage } & Pick<LayerProps, 'highlights' | 'chosen'>

function Marks({ page: { page, turned }, highlights, chosen }: MarksProps) {
  return highlights
    .filter((highlight) => highlight.page === page)
    .flatMap(({ id, kind, color, boxes }) =>
      boxes.map((box, index) => {
        return (
          <span
            key={`${id} ${index}`}
            data-kind={kind}
            data-chosen={id === chosen || undefined}
            className="mark"
            style={{ ...placed(turnBox(box, turned)), color: markColor(color) }}
          />
        )
      }),
    )
}

const FLASH_MS = 2400

type FlashProps = { page: DrawnPage; boxes: Box[]; onEnd: () => void }

/** Its time starts when the page is drawn, which can take a while. */
function Flash({ page: { turned }, boxes, onEnd }: FlashProps) {
  const end = useEffectEvent(onEnd)
  useEffect(() => {
    const timer = setTimeout(() => end(), FLASH_MS)
    return () => clearTimeout(timer)
  }, [])
  return boxes.map((box, index) => (
    <span key={index} className="flash" style={placed(turnBox(box, turned))} />
  ))
}

const placed = ({ x, y, w, h }: Box) => ({
  left: `${x * 100}%`,
  top: `${y * 100}%`,
  width: `${w * 100}%`,
  height: `${h * 100}%`,
})
