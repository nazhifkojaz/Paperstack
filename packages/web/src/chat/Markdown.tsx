import { Link } from '@tanstack/react-router'
import { createContext, memo, use, useMemo } from 'react'
import Markdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { type Citation, type FindPaper, markCitations } from '@/chat/citations'

type OnCite = (citation: Citation) => void
const Cite = createContext<OnCite>(() => undefined)

const components: Components = { a: Anchor }

/** Formats an answer. It is only ever shown as text: HTML in it stays visible, and
 *  pictures are left out, because loading one tells its server what was asked. */
export default function FormattedAnswer({
  text,
  onCite = () => undefined,
  find,
}: {
  text: string
  onCite?: OnCite | undefined
  find?: FindPaper | undefined
}) {
  return (
    <Cite value={onCite}>
      <Formatted text={text} find={find} />
    </Cite>
  )
}

const Formatted = memo(function Formatted({
  text,
  find,
}: {
  text: string
  find: FindPaper | undefined
}) {
  const plugins = useMemo(() => [remarkGfm, () => markCitations(find)], [find])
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
  'data-paper'?: string
}

const cited =
  'border-b border-stamp px-0.5 font-mono text-[0.9375rem] leading-tight whitespace-nowrap text-stamp hover:bg-stock-raised'

function Anchor({ href, children, ...place }: AnchorProps) {
  const onCite = use(Cite)
  const { 'data-first': first, 'data-last': last, 'data-claim': claim = '' } = place
  if (first === undefined) {
    return (
      <a href={href} target="_blank" rel="noopener noreferrer">
        {children}
      </a>
    )
  }
  const paperId = place['data-paper']
  if (paperId) {
    return (
      <Link
        to="/papers/$paperId"
        params={{ paperId }}
        search={{ page: Number(first) }}
        state={{ claim }}
        className={cited}
        style={{ textDecoration: 'none' }}
      >
        {children}
      </Link>
    )
  }
  return (
    <button
      type="button"
      onClick={() => onCite({ first: Number(first), last: Number(last ?? first), claim })}
      className={cited}
    >
      {children}
    </button>
  )
}
