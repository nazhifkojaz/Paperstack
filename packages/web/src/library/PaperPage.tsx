import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { getPdf, type PdfResponse } from 'api-client'
import { useEffect } from 'react'
import { ask, messageOf } from '@/api'
import { paperRoute } from '@/router'
import { buttonClass } from '@/ui/Button'

/** Stands in for the reader, which is the next part of the new app. Until then
 *  a paper opens in the browser's own viewer. */
export function PaperPage() {
  const { paperId } = paperRoute.useParams()
  const { page } = paperRoute.useSearch()
  const paper = useQuery({
    queryKey: ['paper', paperId],
    queryFn: ({ signal }) => ask(getPdf({ signal, path: { pdf_id: paperId } })),
  })
  const address = paper.data && addressOf(paper.data, page)

  useEffect(() => {
    // Going back then leads to the library, not to this page.
    if (address) window.location.replace(address)
  }, [address])

  return (
    <main id="main" className="flex flex-col items-start gap-4 p-8">
      <title>Paperstack</title>
      {paper.isPending || address ? (
        <p role="status">Opening the paper</p>
      ) : (
        <>
          <h1 className="page-title">This paper can’t be opened</h1>
          <p>{paper.isError ? messageOf(paper.error) : 'Its file is missing.'}</p>
          <Link to="/" className={buttonClass()}>
            Go to your library
          </Link>
        </>
      )}
    </main>
  )
}

function addressOf({ id, has_file, source_url }: PdfResponse, page?: number): string | null {
  const at = page ? `#page=${page}` : ''
  if (has_file) return `/v1/pdfs/${id}/content${at}`
  return source_url && /^https?:\/\//i.test(source_url) ? source_url + at : null
}
