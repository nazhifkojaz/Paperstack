import { PaperBrowser } from '@/library/PaperBrowser'
import type { PaperSearch } from '@/library/search'
import { libraryRoute } from '@/router'

export function LibraryPage() {
  const search = libraryRoute.useSearch()
  const navigate = libraryRoute.useNavigate()
  const heading = headingOf(search)
  return (
    <main id="main" className="flex min-w-0 flex-col gap-6 px-4 pt-6 pb-28 sm:px-8">
      <title>{`${heading} | Paperstack`}</title>
      <PaperBrowser
        heading={heading}
        search={search}
        onSearch={(search, options) => void navigate({ search, ...options })}
      />
    </main>
  )
}

function headingOf({ q, show }: PaperSearch): string {
  if (q) return 'Results'
  if (show === 'reading') return 'Reading now'
  if (show === 'unfiled') return 'Not in a collection'
  return 'All papers'
}
