import type { Paper } from 'api-client'
import { HighlightMarks, PaperAbout, PaperLink } from '@/library/PaperParts'
import { authorLine, readingPlace } from '@/library/papers'
import type { Selection } from '@/library/selection'
import { CheckIcon } from '@/ui/icons'

const grid = 'grid grid-cols-[repeat(auto-fill,minmax(min(20rem,100%),1fr))] gap-5'

export function PaperCards({ papers, selection }: { papers: Paper[]; selection: Selection }) {
  return (
    <ul className={grid}>
      {papers.map((paper) => (
        <li key={paper.id} className="grid">
          <PaperCard paper={paper} selection={selection} />
        </li>
      ))}
    </ul>
  )
}

function PaperCard({ paper, selection }: { paper: Paper; selection: Selection }) {
  const isChosen = selection.has(paper.id)
  return (
    <article
      className={`card flex min-h-66 min-w-0 flex-col px-5 pt-4 pb-1.5 ${isChosen ? 'outline-2 outline-stamp' : ''}`}
    >
      <p className="flex justify-between gap-3 border-b border-rule pb-2 font-mono text-soft">
        <span className="min-w-0 truncate">{paper.key ?? 'no author yet'}</span>
        <span>{paper.year}</span>
      </p>
      <h2 className="mt-3 mb-1 font-serif text-[1.3125rem] leading-[1.18] font-medium text-pretty">
        <PaperLink paper={paper} />
      </h2>
      <p className="text-soft">{authorLine(paper)}</p>
      <div className="mt-2.5 mb-3">
        <PaperAbout paper={paper} />
      </div>
      <div className="mt-auto grid grid-cols-[1fr_2.75rem_1fr] items-center">
        <span className="font-mono text-[0.8125rem] text-soft">{readingPlace(paper)}</span>
        <button
          type="button"
          aria-pressed={isChosen}
          aria-label={`Select ${paper.title}`}
          onClick={() => selection.toggle(paper)}
          className="group grid size-11 place-items-center"
        >
          <span
            className={
              isChosen
                ? 'hole-chosen'
                : 'hole group-hover:outline-2 group-hover:-outline-offset-2 group-hover:outline-stamp'
            }
          >
            {isChosen && <CheckIcon />}
          </span>
        </button>
        <span className="justify-self-end">
          <HighlightMarks highlights={paper.highlights} />
        </span>
      </div>
    </article>
  )
}

export function LoadingCards() {
  return (
    <div role="status">
      <span className="sr-only">Loading your papers</span>
      <div className={grid}>
        {Array.from({ length: 6 }, (_, place) => (
          <div key={place} className="card min-h-66 px-5 pt-10">
            <div className="border-t border-rule" />
          </div>
        ))}
      </div>
    </div>
  )
}
