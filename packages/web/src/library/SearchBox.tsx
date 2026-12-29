import { useEffect, useEffectEvent, useState } from 'react'
import { SearchIcon } from '@/ui/icons'

const PAUSE_MS = 300

type Props = {
  q: string
  where: string
  onSearch: (q: string, options: { replace: boolean }) => void
}

/** Searches once someone stops typing for a moment. */
export function SearchBox({ q, where, onSearch }: Props) {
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
  const send = useEffectEvent(() => {
    setSent(wanted)
    // Going back leaves the search as a whole, not letter by letter.
    onSearch(wanted, { replace: q !== '' })
  })
  useEffect(() => {
    if (wanted === q) return
    const timer = setTimeout(() => send(), PAUSE_MS)
    return () => clearTimeout(timer)
  }, [wanted, q])

  return (
    <label className="flex h-12 flex-[1_1_20rem] items-center gap-3 rounded-t-card border-b-2 border-ink bg-stock px-4 focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-stamp">
      <SearchIcon />
      <input
        type="search"
        aria-label="Search titles, authors and full text"
        placeholder={`Search titles, authors and the full text of ${where}`}
        value={text}
        maxLength={300}
        onChange={(event) => setText(event.target.value)}
        className="h-11 min-w-0 flex-1 bg-transparent text-[0.9375rem] text-ellipsis outline-none placeholder:text-soft"
      />
    </label>
  )
}
