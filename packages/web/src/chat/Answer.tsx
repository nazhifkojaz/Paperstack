import { lazy, Suspense } from 'react'
import type { Citation, FindPaper } from '@/chat/citations'

// Large, and not needed to open a paper.
const Markdown = lazy(() => import('@/chat/Markdown'))

type Props = {
  text: string
  /** Shows a cited place in the paper that is open. */
  onCite?: ((citation: Citation) => void) | undefined
  /** For answers about several papers. Their citations lead to the reader. */
  find?: FindPaper | undefined
}

/** What a model answered. Its bare text is shown until the rest has loaded. */
export function Answer(props: Props) {
  return (
    <Suspense fallback={<p className="wrap-break-word whitespace-pre-line">{props.text}</p>}>
      <Markdown {...props} />
    </Suspense>
  )
}
