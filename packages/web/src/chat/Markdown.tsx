import { createContext, memo, use } from 'react'
import Markdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { type Citation, markCitations } from '@/chat/citations'

type OnCite = (citation: Citation) => void
const Cite = createContext<OnCite>(() => undefined)

const plugins = [remarkGfm, markCitations]
const components: Components = { a: Anchor }

/** Formats an answer. It is only ever shown as text: HTML in it stays visible, and
 *  pictures are left out, because loading one tells its server what was asked. */
export default function FormattedAnswer({ text, onCite }: { text: string; onCite: OnCite }) {
  return (
    <Cite value={onCite}>
      <Formatted text={text} />
    </Cite>
  )
}

const Formatted = memo(function Formatted({ text }: { text: string }) {
  return (
    <div className="written">
      <Markdown remarkPlugins={plugins} components={components} disallowedElements={['img']}>
        {text}
      </Markdown>
    </div>
  )
})

type AnchorProps = {
  href?: string | undefined
  children?: React.ReactNode
  'data-first'?: number | string
  'data-last'?: number | string
  'data-claim'?: string
}

function Anchor({ href, children, ...cited }: AnchorProps) {
  const onCite = use(Cite)
  const { 'data-first': first, 'data-last': last, 'data-claim': claim } = cited
  if (first === undefined) {
    return (
      <a href={href} target="_blank" rel="noopener noreferrer">
        {children}
      </a>
    )
  }
  return (
    <button
      type="button"
      onClick={() =>
        onCite({ first: Number(first), last: Number(last ?? first), claim: claim ?? '' })
      }
      className="mx-0.5 border-b border-stamp px-1 font-mono text-[0.9375rem] leading-tight whitespace-nowrap text-stamp hover:bg-stock-raised"
    >
      {children}
    </button>
  )
}
