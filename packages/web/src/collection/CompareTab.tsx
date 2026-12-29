import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  bulkSummarizeCollection,
  generateSummary,
  type Paper,
  type Row,
  type Table,
  updateSummary,
} from 'api-client'
import { useEffect, useRef, useState } from 'react'
import { ask, messageOf } from '@/api'
import { labelOf } from '@/chat/names'
import { refreshInsights, tableQuery } from '@/collection/queries'
import { modelLine, useModel } from '@/credits'
import { PaperLink } from '@/library/PaperParts'
import { creditsQuery } from '@/queries'
import { Button } from '@/ui/Button'
import { Problem } from '@/ui/Field'

const COLUMNS = [
  ['problem', 'Problem'],
  ['method', 'Method'],
  ['dataset', 'Data'],
  ['result', 'Result'],
] as const
type Column = (typeof COLUMNS)[number][0]

/** What each paper is about, side by side. */
export function CompareTab({ id, papers }: { id: string; papers: Paper[] }) {
  const queryClient = useQueryClient()
  const table = useQuery(tableQuery(id))
  const rows = new Map(table.data?.rows.map((row) => [row.paper_id, row]))
  const isWriting = table.data?.rows.some(({ state }) => state === 'writing') ?? false
  useEffect(() => {
    if (!isWriting) return
    return () => {
      void queryClient.invalidateQueries({ queryKey: creditsQuery.queryKey })
      void refreshInsights(queryClient, id)
    }
  }, [isWriting, queryClient, id])

  if (!table.data) {
    return table.isError ? (
      <Problem>{messageOf(table.error)}</Problem>
    ) : (
      <p role="status">Getting the table</p>
    )
  }
  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
        <p className="text-[0.9375rem]">
          Click a cell to correct it. What you write stays when rows are filled in again.
        </p>
        <FillIn id={id} rows={table.data.rows} />
      </div>
      <div
        role="region"
        aria-label="Comparison"
        tabIndex={0}
        className="relative shrink-0 overflow-x-auto shadow-lift"
      >
        <table className="w-full min-w-245 table-fixed border-separate border-spacing-0 bg-stock text-left">
          <thead>
            <tr>
              {['Paper', ...COLUMNS.map(([, name]) => name)].map((name) => (
                <th
                  key={name}
                  scope="col"
                  className="border-b-2 border-ink px-3.5 py-2.5 font-semibold"
                >
                  {name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {papers.map((paper) => {
              const row = rows.get(paper.id)
              return row && <PaperRow key={paper.id} id={id} paper={paper} row={row} />
            })}
          </tbody>
        </table>
      </div>
    </>
  )
}

function FillIn({ id, rows }: { id: string; rows: Row[] }) {
  const queryClient = useQueryClient()
  const model = useModel('analysis')
  const fill = useMutation({
    mutationFn: () => ask(bulkSummarizeCollection({ path: { collection_id: id } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: tableQuery(id).queryKey }),
  })
  const writing = rows.filter(({ state }) => state === 'writing').length
  const open = rows.filter(({ state }) => state === 'empty' || state === 'failed').length
  if (open === 0 && writing === 0) return null
  return (
    <div className="flex flex-wrap items-center justify-end gap-x-4 gap-y-1">
      {fill.isError && <Problem>{messageOf(fill.error)}</Problem>}
      {writing > 0 && (
        <p role="status">
          Filling in {writing === 1 ? 'one row' : `${writing} rows`}. You can go on working.
        </p>
      )}
      {open > 0 && (
        <>
          <span className="text-[0.8125rem] text-soft">{modelLine(model)}</span>
          <Button
            look="solid"
            disabled={fill.isPending || model.isOut}
            onClick={() => fill.mutate()}
          >
            Fill in {open === 1 ? 'the empty row' : `${open} empty rows`}
          </Button>
        </>
      )}
    </div>
  )
}

type PaperRowProps = { id: string; paper: Paper; row: Row }

function PaperRow({ id, paper, row }: PaperRowProps) {
  const queryClient = useQueryClient()
  const again = useMutation({
    mutationFn: () => ask(generateSummary({ path: { pdf_id: paper.id } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: tableQuery(id).queryKey }),
  })
  const isEmpty = COLUMNS.every(([column]) => !row[column])
  return (
    <tr className="align-top">
      <th scope="row" className="border-b border-rule px-3.5 py-3 font-normal">
        <span className="block font-serif text-base leading-tight">
          <PaperLink paper={paper} />
        </span>
        <span className="font-mono text-soft">{paper.key}</span>
        {row.state === 'writing' && (
          <span className="mt-2 flex flex-col gap-1.5">
            Reading it
            <span aria-hidden className="working-bar" />
          </span>
        )}
        {row.state === 'failed' && (
          <span className="mt-1 block">
            {again.isError
              ? messageOf(again.error)
              : (row.error ?? 'Filling this in didn’t work.')}{' '}
            <Button
              look="link"
              disabled={again.isPending}
              aria-label={`Try again for ${labelOf(paper)}`}
              onClick={() => again.mutate()}
            >
              Try again
            </Button>
          </span>
        )}
      </th>
      {COLUMNS.map(([column, name], at) => (
        <td key={column} className="h-px border-b border-rule">
          <Cell
            id={id}
            row={row}
            column={column}
            label={`${name}, ${labelOf(paper)}`}
            placeholder={
              isEmpty && at === 0 && row.state === 'empty' ? 'Not filled in yet' : ''
            }
          />
        </td>
      ))}
    </tr>
  )
}

type CellProps = {
  id: string
  row: Row
  column: Column
  label: string
  placeholder: string
}

function Cell({ id, row, column, label, placeholder }: CellProps) {
  const queryClient = useQueryClient()
  const { queryKey } = tableQuery(id)
  const text = row[column] ?? ''
  const [draft, setDraft] = useState<string | null>(null)
  const usesKeyboard = useRef(false)
  const save = useMutation({
    mutationFn: (words: string) =>
      ask(updateSummary({ path: { pdf_id: row.paper_id }, body: { [column]: words || null } })),
    onSuccess: (_, words) => {
      queryClient.setQueryData<Table>(queryKey, (table) => table && changed(table, words))
      setDraft(null)
      void refreshInsights(queryClient, id)
    },
  })
  const changed = ({ rows }: Table, words: string): Table => ({
    rows: rows.map((other) =>
      other.paper_id === row.paper_id
        ? {
            ...other,
            [column]: words || null,
            edited: [...new Set([...(other.edited ?? []), column])],
          }
        : other,
    ),
  })

  const finish = () => {
    if (draft === null || save.isPending) return
    const words = draft.trim()
    if (words === text.trim()) setDraft(null)
    else save.mutate(words)
  }

  if (draft === null) {
    return (
      <button
        ref={(button) => {
          if (usesKeyboard.current && document.activeElement === document.body) button?.focus()
          usesKeyboard.current = false
        }}
        type="button"
        disabled={row.state === 'writing'}
        onClick={() => setDraft(text)}
        className="flex h-full min-h-11 w-full flex-col items-start justify-start px-3.5 py-3 text-left wrap-break-word whitespace-pre-line -outline-offset-2! not-disabled:hover:bg-stock-raised disabled:opacity-100!"
      >
        <span className="sr-only">{label}:</span>{' '}
        {text || <span className="text-soft">{placeholder}</span>}
        {row.edited?.includes(column) && (
          <span className="mt-0.5 font-mono text-[0.8125rem] text-stamp">edited by you</span>
        )}
      </button>
    )
  }
  return (
    <div className="flex flex-col gap-1 p-1.5">
      <textarea
        aria-label={label}
        autoFocus
        value={draft}
        maxLength={10_000}
        disabled={save.isPending}
        onFocus={({ currentTarget: area }) => {
          area.setSelectionRange(area.value.length, area.value.length)
        }}
        onChange={(event) => setDraft(event.target.value)}
        onBlur={finish}
        onKeyDown={(event) => {
          usesKeyboard.current = true
          if (event.key === 'Escape') {
            save.reset()
            setDraft(null)
          } else if (
            event.key === 'Enter' &&
            !event.shiftKey &&
            !event.nativeEvent.isComposing
          ) {
            event.preventDefault()
            event.currentTarget.blur()
          }
        }}
        className="field-sizing-content min-h-20 w-full resize-none bg-stock-raised px-2 py-1.5"
      />
      {save.isError && <Problem>{messageOf(save.error)}</Problem>}
    </div>
  )
}
