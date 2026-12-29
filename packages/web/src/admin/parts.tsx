import { Link } from '@tanstack/react-router'
import type { UseQueryResult } from '@tanstack/react-query'
import { type ReactNode, useId } from 'react'
import { messageOf } from '@/api'
import { asCsv } from '@/admin/format'
import { PER_PAGE } from '@/admin/queries'
import { Button, buttonClass } from '@/ui/Button'
import { Problem } from '@/ui/Field'
import { saveAs } from '@/ui/saveAs'

type HeadProps = { title: string; about: ReactNode; count?: string; children?: ReactNode }

/** What a page is called, what it is for, and what can be done with all of it. */
export function PageHead({ title, about, count, children }: HeadProps) {
  return (
    <header className="flex flex-wrap items-end justify-between gap-x-8 gap-y-3">
      <title>{`${title} | Paperstack admin`}</title>
      <div className="flex max-w-prose min-w-0 flex-col gap-1.5">
        <h1 className="page-title wrap-anywhere">{title}</h1>
        <p>{about}</p>
        {count && <p className="font-mono text-soft">{count}</p>}
      </div>
      {children && <div className="flex flex-wrap items-center gap-2">{children}</div>}
    </header>
  )
}

type SectionProps = { title: string; about?: string; children: ReactNode }

export function Section({ title, about, children }: SectionProps) {
  const id = useId()
  return (
    <section aria-labelledby={id} className="flex flex-col gap-4 border-t border-soft pt-4">
      <div className="flex max-w-prose flex-col gap-1">
        <h2 id={id} className="font-serif text-2xl leading-tight font-medium">
          {title}
        </h2>
        {about && <p>{about}</p>}
      </div>
      {children}
    </section>
  )
}

type LoadedProps<T> = { query: UseQueryResult<T>; children: (data: T) => ReactNode }

/** Shows what a query brings, or that it is on its way, or why it didn't come. */
export function Loaded<T>({ query, children }: LoadedProps<T>) {
  if (query.isPending) {
    return (
      <div role="status" className="flex max-w-xs flex-col gap-2">
        Loading
        <div className="working-bar" />
      </div>
    )
  }
  if (query.data === undefined) {
    return (
      <div className="flex flex-col items-start gap-2">
        <Problem>{messageOf(query.error)}</Problem>
        <Button onClick={() => void query.refetch()}>Try again</Button>
      </div>
    )
  }
  return children(query.data)
}

export function Figures({ children }: { children: ReactNode }) {
  return (
    <dl className="card grid grid-cols-2 overflow-hidden md:grid-cols-3 xl:grid-cols-6">
      {children}
    </dl>
  )
}

type FigureProps = { name: string; value: string; note?: string; isBad?: boolean }

export function Figure({ name, value, note, isBad = false }: FigureProps) {
  return (
    <div className="-mt-px -ml-px flex flex-col border-t border-l border-rule px-4 py-3">
      <dt className="text-[0.8125rem]">{name}</dt>
      <dd className="font-serif text-[1.75rem] leading-tight font-medium">{value}</dd>
      {note && (
        <dd className={`text-[0.8125rem] ${isBad ? 'font-medium text-stamp' : 'text-soft'}`}>
          {note}
        </dd>
      )}
    </div>
  )
}

/** One word about a row. Red when it asks for a look. */
export function Tag({ children, isBad = false }: { children: ReactNode; isBad?: boolean }) {
  return (
    <span
      className={`inline-block shrink-0 rounded-card border px-1.5 text-[0.8125rem] whitespace-nowrap ${isBad ? 'border-stamp font-medium text-stamp' : 'border-soft text-soft'}`}
    >
      {children}
    </span>
  )
}

export type Column<Row> = {
  name: string
  /** What goes into the CSV file, and on the page unless `show` makes more of it. */
  value: (row: Row) => string | number | null | undefined
  show?: (row: Row) => ReactNode
  /** How to write a number, for a column that has them. */
  format?: (value: number | null) => string
}

type TableProps<Row> = {
  /** Read aloud, and the name of the CSV file. */
  name: string
  columns: Column<Row>[]
  rows: Row[]
  rowKey: (row: Row) => string
  empty: string
}

export function DataTable<Row>({ name, columns, rows, rowKey, empty }: TableProps<Row>) {
  if (rows.length === 0) return <p>{empty}</p>

  function save() {
    const all = rows.map((row) =>
      Object.fromEntries(columns.map((column) => [column.name, column.value(row) ?? null])),
    )
    saveAs(`${name.toLowerCase()}.csv`, asCsv(all), 'text/csv')
  }

  return (
    <div className="flex flex-col items-end">
      <TableFrame name={name}>
        <thead>
          <tr className="border-b border-ink">
            {columns.map(({ name, format }) => (
              <th
                key={name}
                scope="col"
                className={`px-4 py-2.5 font-semibold whitespace-nowrap ${format ? 'text-right' : ''}`}
              >
                {name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={rowKey(row)} className="border-b border-rule last:border-0">
              {columns.map((column, index) => (
                <Cell
                  key={column.name}
                  isFirst={index === 0}
                  isNumber={column.format !== undefined}
                >
                  {column.show ? column.show(row) : written(column, row)}
                </Cell>
              ))}
            </tr>
          ))}
        </tbody>
      </TableFrame>
      <Button look="link" aria-label={`Save as CSV: ${name}`} onClick={save}>
        Save as CSV
      </Button>
    </div>
  )
}

function written<Row>({ value, format }: Column<Row>, row: Row) {
  const it = value(row) ?? null
  return format && typeof it !== 'string' ? format(it) : it
}

type CellProps = { isFirst: boolean; isNumber: boolean; children: ReactNode }

function Cell({ isFirst, isNumber, children }: CellProps) {
  if (isFirst) {
    return (
      <th scope="row" className="min-w-48 px-4 py-2.5 font-medium">
        {children}
      </th>
    )
  }
  return (
    <td className={`px-4 py-2.5 ${isNumber ? 'text-right font-mono whitespace-nowrap' : ''}`}>
      {children}
    </td>
  )
}

type FrameProps = { name: string; children: ReactNode }

/** A table that scrolls by itself when it is wider than the screen, also with the
 *  arrow keys, which is what it can be focused for. */
export function TableFrame({ name, children }: FrameProps) {
  return (
    <div role="group" aria-label={name} tabIndex={0} className="card w-full overflow-x-auto">
      <table className="w-full border-collapse text-left align-top">
        <caption className="sr-only">{name}</caption>
        {children}
      </table>
    </div>
  )
}

type PagesProps = { page: number; total: number; newer: string; older: string }

/** The way to the next page of a long list. */
export function Pages({ page, total, newer, older }: PagesProps) {
  if (total <= PER_PAGE && page === 1) return null
  const first = (page - 1) * PER_PAGE + 1
  const last = Math.min(page * PER_PAGE, total)
  const to = (next: number) => (search: Record<string, unknown>) => {
    const { page: _, ...others } = search
    return next > 1 ? { ...others, page: next } : others
  }
  return (
    <nav aria-label="Pages" className="flex flex-wrap items-center justify-between gap-3">
      <p className="font-mono">
        {first > total ? 'Nothing here' : `${first} to ${last}`} of {total}
      </p>
      <div className="flex gap-2">
        {page > 1 && (
          <Link to="." search={to(page - 1)} className={buttonClass()}>
            {newer}
          </Link>
        )}
        {last < total && (
          <Link to="." search={to(page + 1)} className={buttonClass()}>
            {older}
          </Link>
        )}
      </div>
    </nav>
  )
}
