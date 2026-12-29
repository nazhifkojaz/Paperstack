import type { Highlight } from 'api-client'
import { type ColorName, markColor } from '@/reader/highlights'
import type { Pdf } from '@/reader/pdf/openPdf'
import type { PaperView } from '@/reader/pdf/PaperView'
import { sectionAt, spotOf, useSections } from '@/reader/sections'
import { useView } from '@/reader/view'

type Props = { paperId: string; pdf: Pdf; view: PaperView; highlights: Highlight[] }

/** How far below the top of the screen people read, as a share of a page. */
const READING = 0.25

export function Outline({ paperId, pdf, view, highlights }: Props) {
  const sections = useSections(paperId, pdf)
  const current = useView(view, ({ top }) =>
    sectionAt(sections, { page: top.page, y: top.y + READING }),
  )
  if (sections.length < 2) return null

  const colors = new Map<number, Set<ColorName>>()
  for (const highlight of highlights) {
    if (highlight.boxes.length === 0) continue
    const section = sectionAt(sections, spotOf(highlight))
    colors.set(section, (colors.get(section) ?? new Set()).add(highlight.color))
  }

  return (
    <nav
      aria-label="Outline"
      className="hidden w-56 shrink-0 flex-col overflow-y-auto px-2 pt-3 pb-6 xl:flex"
    >
      {sections.map((section, index) => (
        <button
          key={index}
          type="button"
          aria-current={index === current ? 'location' : undefined}
          onClick={() => {
            view.leave()
            view.show(section)
          }}
          style={{ paddingLeft: `${Math.min(section.level, 4) * 0.75 - 0.25}rem` }}
          className="grid min-h-11 shrink-0 grid-cols-[1fr_auto] items-center gap-x-2 gap-y-0.5 rounded-card py-1 pr-2 text-left leading-tight hover:bg-stock-raised aria-[current]:bg-stock"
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
