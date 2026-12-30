import type { Highlight } from 'api-client'
import { useEffect, useRef } from 'react'
import { type ColorName, markColor } from '@/reader/highlights'
import type { Heading } from '@/reader/pdf/openPdf'
import type { PaperView } from '@/reader/pdf/PaperView'
import { sectionAt, spotOf } from '@/reader/sections'
import { useView } from '@/reader/view'

type Props = {
  sections: Heading[]
  view: PaperView
  highlights: Highlight[]
  /** Set where it lies over the pages, because there is no room next to them. */
  onClose?: (() => void) | undefined
}

/** How far below the top of the screen people read, as a share of a page. */
const READING = 0.25

export function Outline({ sections, view, highlights, onClose }: Props) {
  const ref = useRef<HTMLElement>(null)
  const current = useView(view, ({ top }) =>
    sectionAt(sections, { page: top.page, y: top.y + READING }),
  )
  useEffect(() => {
    const { current: nav } = ref
    const here = nav?.querySelector('[aria-current]')
    if (here) here.scrollIntoView({ block: 'nearest' })
    else if (nav) nav.scrollTop = 0 // before the first section
  }, [current])

  const isOver = onClose !== undefined
  useEffect(() => {
    if (!isOver) return
    const { current: nav } = ref
    const here = nav?.querySelector<HTMLElement>('[aria-current]')
    ;(here ?? nav?.querySelector('button'))?.focus()
  }, [isOver])

  const colors = new Map<number, Set<ColorName>>()
  for (const highlight of highlights) {
    if (highlight.boxes.length === 0) continue
    const section = sectionAt(sections, spotOf(highlight))
    colors.set(section, (colors.get(section) ?? new Set()).add(highlight.color))
  }

  const close = () => {
    if (!onClose) return
    onClose()
    view.container.focus({ preventScroll: true })
  }
  return (
    <nav
      ref={ref}
      aria-label="Outline"
      onKeyDown={({ key }) => {
        if (key === 'Escape') close()
      }}
      className={`flex shrink-0 flex-col overflow-y-auto px-2 pt-3 pb-6 ${onClose ? 'absolute inset-y-0 left-0 z-10 w-[min(18rem,85%)] bg-ground shadow-lift' : 'w-56'}`}
    >
      {sections.map((section, index) => (
        <button
          key={index}
          type="button"
          aria-current={index === current ? 'location' : undefined}
          onClick={() => {
            view.leave()
            view.show(section)
            close()
          }}
          style={{ paddingLeft: `${Math.min(section.level, 4) * 0.75 - 0.25}rem` }}
          className="grid min-h-11 shrink-0 scroll-my-14 grid-cols-[1fr_auto] items-center gap-x-2 gap-y-0.5 rounded-card py-1 pr-2 text-left leading-tight hover:bg-stock-raised aria-[current]:bg-stock"
        >
          <span
            className={`min-w-0 wrap-break-word ${section.level === 1 ? 'font-semibold' : ''}`}
          >
            {section.title}
          </span>
          <span className="font-mono">{section.page}</span>
          {colors.has(index) && (
            <span aria-hidden className="col-span-full flex gap-[3px]">
              {[...(colors.get(index) ?? [])].map((color) => (
                <span
                  key={color}
                  className="h-1 w-3"
                  style={{ background: markColor(color) }}
                />
              ))}
            </span>
          )}
        </button>
      ))}
    </nav>
  )
}
