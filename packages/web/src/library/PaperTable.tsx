import type { Paper } from 'api-client'
import type { ReactNode } from 'react'
import { HighlightMarks, PaperLink } from '@/library/PaperParts'
import { authorLine, readingPlace } from '@/library/papers'
import type { LibrarySearch } from '@/library/search'
import type { Selection } from '@/library/selection'

type Order = Pick<LibrarySearch, 'sort' | 'reverse'>

type Props = {
  papers: Paper[]
  selection: Selection
  order: Order
  onOrder: (order: Order) => void
}

export function PaperTable({ papers, selection, order, onOrder }: Props) {
  const allChosen = papers.every(({ id }) => selection.has(id))
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-150 table-fixed border-collapse text-left">
        <thead>
          <tr className="border-b border-ink">
            <th scope="col" className="w-12">
              <Checkbox
                label="Select all shown"
                isChecked={allChosen}
                onChange={() => (allChosen ? selection.clear() : selection.add(papers))}
              />
            </th>
            <SortHeading by="title" order={order} onOrder={onOrder}>
              Paper
            </SortHeading>
            <SortHeading by="year" order={order} onOrder={onOrder} width="w-22">
              Year
            </SortHeading>
            <SortHeading by="read" order={order} onOrder={onOrder} width="w-38">
              Reading
            </SortHeading>
            <th scope="col" className="w-34 font-semibold">
              Highlights
            </th>
          </tr>
        </thead>
        <tbody>
          {papers.map((paper) => (
            <tr
              key={paper.id}
              className={`border-b border-rule align-top ${selection.has(paper.id) ? 'bg-stock' : ''}`}
            >
              <td className="py-1.5">
                <Checkbox
                  label={`Select ${paper.title}`}
                  isChecked={selection.has(paper.id)}
                  onChange={() => selection.toggle(paper)}
                />
              </td>
              <th scope="row" className="py-2.5 pr-3 font-normal">
                <span className="block font-serif text-[1.0625rem] leading-tight">
                  <PaperLink paper={paper} />
                </span>
                <span className="mt-0.5 block text-soft">{authorLine(paper)}</span>
              </th>
              <td className="py-3 font-mono text-[0.9375rem]">{paper.year}</td>
              <td className="py-3 pr-3">{shortState(paper)}</td>
              <td className="py-4">
                <HighlightMarks highlights={paper.highlights} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function shortState(paper: Paper): string {
  if (paper.state === 'working') return 'getting ready'
  if (paper.state === 'failed') {
    return paper.problem === 'no_text' ? 'scan without text' : 'not searchable'
  }
  return readingPlace(paper)
}

type HeadingProps = {
  by: NonNullable<Order['sort']>
  order: Order
  onOrder: (order: Order) => void
  width?: string
  children: ReactNode
}

function SortHeading({ by, order, onOrder, width = '', children }: HeadingProps) {
  const isUsed = order.sort === by
  // A title goes up from A; the newest year and the last one read come first.
  const goesUp = (by === 'title') !== (order.reverse ?? false)
  return (
    <th
      scope="col"
      aria-sort={isUsed ? (goesUp ? 'ascending' : 'descending') : undefined}
      className={width}
    >
      <button
        type="button"
        onClick={() =>
          onOrder(isUsed && !order.reverse ? { sort: by, reverse: true } : { sort: by })
        }
        className="-ml-1.5 min-h-11 rounded-card px-1.5 font-semibold hover:bg-stock-raised"
      >
        {children} <span aria-hidden>{isUsed && (goesUp ? '↑' : '↓')}</span>
      </button>
    </th>
  )
}

type CheckboxProps = { label: string; isChecked: boolean; onChange: () => void }

function Checkbox({ label, isChecked, onChange }: CheckboxProps) {
  return (
    <label className="grid size-11 cursor-pointer place-items-center">
      <input
        type="checkbox"
        aria-label={label}
        checked={isChecked}
        onChange={onChange}
        className="size-4.5 accent-stamp"
      />
    </label>
  )
}
