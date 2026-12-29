import { lazy, Suspense } from 'react'
import type { Citation } from '@/chat/citations'

// Large, and not needed to open a paper.
const Markdown = lazy(() => import('@/chat/Markdown'))

type Props = { text: string; onCite: (citation: Citation) => void }

/** What a model answered. Its bare text is shown until the rest has loaded. */
export function Answer({ text, onCite }: Props) {
  return (
    <Suspense fallback={<p className="wrap-break-word whitespace-pre-line">{text}</p>}>
      <Markdown text={text} onCite={onCite} />
    </Suspense>
  )
}
