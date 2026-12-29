import { useEffect, useState } from 'react'
import { libraryRoute } from '@/router'
import { SearchIcon } from '@/ui/icons'

const PAUSE_MS = 300

/** Searches once someone stops typing for a moment. */
export function SearchBox() {
  const search = libraryRoute.useSearch()
  const q = search.q ?? ''
  const navigate = libraryRoute.useNavigate()
  const [text, setText] = useState(q)
  // Tells our own changes of the address from others, such as going back.
  const [seen, setSeen] = useState(q)
  const [sent, setSent] = useState(q)
  if (q !== seen) {
    setSeen(q)
    if (q !== sent) {
      setSent(q)
      setText(q)
    }
  }

  const wanted = text.trim()
  useEffect(() => {
    if (wanted === q) return
    const timer = setTimeout(() => {
      setSent(wanted)
      const { q: old, ...others } = search
      void navigate({
        search: wanted ? { ...others, q: wanted } : others,
        // Going back leaves the search as a whole, not letter by letter.
        replace: q !== '',
      })
    }, PAUSE_MS)
    return () => clearTimeout(timer)
  }, [wanted, q, search, navigate])

  return (
    <label className="flex h-12 flex-[1_1_20rem] items-center gap-3 rounded-t-card border-b-2 border-ink bg-stock px-4 focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-stamp">
      <SearchIcon />
      <input
        type="search"
        aria-label="Search titles, authors and full text"
        placeholder="Search titles, authors and the full text of every paper"
        value={text}
        maxLength={300}
        onChange={(event) => setText(event.target.value)}
        className="h-11 min-w-0 flex-1 bg-transparent text-[0.9375rem] text-ellipsis outline-none placeholder:text-soft"
      />
    </label>
  )
}
