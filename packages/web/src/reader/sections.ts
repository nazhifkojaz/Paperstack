import { useQuery } from '@tanstack/react-query'
import { type Highlight, listSections } from 'api-client'
import { ask } from '@/api'
import { findQuote, LITERAL } from '@/reader/pdf/findQuote'
import type { Heading, Pdf } from '@/reader/pdf/openPdf'

/** The paper's outline. If the file has none, the headings that were found while
 *  indexing it. */
export function useSections(paperId: string, pdf: Pdf): Heading[] {
  const { data } = useQuery({
    queryKey: ['sections', paperId],
    queryFn: async ({ signal }) => {
      const outline = await pdf.outline()
      if (outline.length > 1) return outline
      const sections = await ask(listSections({ signal, path: { paper_id: paperId } }))
      return Promise.all(
        sections.map(async (section) => ({ ...section, y: await topOf(section) })),
      )
    },
    staleTime: Infinity,
  })
  return data ?? []

  async function topOf({ title, page }: { title: string; page: number }): Promise<number> {
    if (page > pdf.pageCount) return 0
    const found = findQuote(await pdf.textOf(page), title)
    if (!found || found.score < LITERAL) return 0
    const [box] = await pdf.boxesOf(page, found.start, found.end)
    return box?.y ?? 0
  }
}

type Spot = { page: number; y: number }

/** Which section a place is in, as an index. -1 is before the first one. */
export function sectionAt(sections: Heading[], { page, y }: Spot): number {
  return sections.findLastIndex(
    (section) => section.page < page || (section.page === page && section.y <= y),
  )
}

export function spotOf({ page, boxes }: Highlight): Spot {
  return { page, y: boxes[0]?.y ?? 0 }
}
