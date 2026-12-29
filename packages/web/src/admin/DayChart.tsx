import { useState } from 'react'
import { amount, utcDay } from '@/admin/format'

export type Series = {
  name: string
  color: `var(--${string})`
  /** One for each day. Nothing means that it isn't known, which isn't zero. */
  values: (number | null)[]
}

type Props = {
  title: string
  days: string[]
  /** What each bar is made of, from the bottom up. */
  series: [Series, ...Series[]]
  show?: (value: number | null) => string
  /** For all days together, when that isn't their sum. */
  overall?: number | null
}

/** A bar for each day. The line above it says what the colours mean and how much it
 *  was: in all, or on the day under the pointer. */
export function DayChart({ title, days, series, show = amount, overall }: Props) {
  const [day, setDay] = useState<number | null>(null)
  const active = day !== null && day < days.length ? day : null

  const totals = days.map((_, index) => sumOf(series.map(({ values }) => values[index])))
  const highest = Math.max(0, ...totals.map((total) => total ?? 0))
  const top = roundUp(highest)
  const highestDay = days[totals.indexOf(highest)]
  const inAll = ({ values }: Series) => (overall === undefined ? sumOf(values) : overall)

  return (
    <figure className="card flex min-w-0 flex-col gap-3 p-4">
      <figcaption className="flex flex-col gap-1">
        <h3 className="font-semibold">{title}</h3>
        <p className="flex flex-wrap gap-x-4 text-[0.8125rem]">
          <span className="min-w-20 text-soft">
            {active === null ? `Last ${days.length} days` : utcDay(days[active] ?? '')}
          </span>
          {series.map((one) => (
            <span key={one.name} className="flex items-center gap-1.5">
              <span className="size-2.5 shrink-0" style={{ background: one.color }} />
              {one.name}
              <span className="font-mono">
                {show(active === null ? inAll(one) : (one.values[active] ?? null))}
              </span>
            </span>
          ))}
        </p>
      </figcaption>

      {highest === 0 ? (
        <p className="grid h-36 place-items-center text-soft">Nothing in this time.</p>
      ) : (
        <div
          role="img"
          aria-label={`${title}. Highest on ${utcDay(highestDay ?? '')}, with ${show(highest)}.`}
          className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-2 text-[0.75rem] text-soft"
        >
          <div className="flex h-32 flex-col justify-between text-right font-mono leading-none">
            {[top, top / 2, 0].map((value) => (
              <span key={value} className="first:-mt-1.5 last:-mb-1.5">
                {value === 0 ? 0 : show(value)}
              </span>
            ))}
          </div>
          <div
            className="relative flex h-32"
            onPointerLeave={({ pointerType }) => {
              // A finger always leaves, and people want to read what they touched.
              if (pointerType === 'mouse') setDay(null)
            }}
          >
            {['top-0', 'top-1/2', 'top-full'].map((place) => (
              <div key={place} className={`absolute inset-x-0 border-t border-rule ${place}`} />
            ))}
            {days.map((iso, index) => (
              <div
                key={iso}
                onPointerEnter={() => setDay(index)}
                className={`relative flex flex-1 justify-center ${active === index ? 'bg-ink/10' : ''}`}
              >
                <Bar series={series} index={index} top={top} />
              </div>
            ))}
          </div>
          <div className="relative col-start-2 mt-1.5 h-4">
            {ticks(days.length).map((index) => (
              <span
                key={index}
                className="absolute -translate-x-1/2 whitespace-nowrap"
                style={{ left: `${((index + 0.5) / days.length) * 100}%` }}
              >
                {utcDay(days[index] ?? '')}
              </span>
            ))}
          </div>
        </div>
      )}

      <details>
        <summary className="text-[0.8125rem] underline underline-offset-3">
          Numbers for each day
        </summary>
        <div
          role="group"
          aria-label={title}
          tabIndex={0}
          className="mt-2 max-h-72 overflow-auto"
        >
          <table className="w-full text-left">
            <caption className="sr-only">{title}</caption>
            <thead>
              <tr>
                <th scope="col">Day</th>
                {series.map(({ name }) => (
                  <th key={name} scope="col" className="text-right">
                    {name}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {days.map((iso, index) => (
                <tr key={iso} className="border-t border-rule">
                  <th scope="row" className="py-1 font-normal whitespace-nowrap">
                    {utcDay(iso)}
                  </th>
                  {series.map(({ name, values }) => (
                    <td key={name} className="py-1 text-right font-mono">
                      {show(values[index] ?? null)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </figure>
  )
}

function Bar({ series, index, top }: { series: Series[]; index: number; top: number }) {
  const parts = series.filter(({ values }) => values[index])
  return (
    <div className="flex h-full w-3/4 max-w-6 flex-col-reverse">
      {parts.map(({ name, color, values }, place) => (
        <div
          key={name}
          // Something small still has to show, and the parts are kept apart by a gap.
          className="min-h-[3px] border-b-2 border-transparent bg-clip-padding first:border-b-0 last:rounded-t-card"
          style={{
            height: `${((values[index] ?? 0) / top) * 100}%`,
            backgroundColor: color,
          }}
          data-testid={place === 0 ? 'bar' : undefined}
        />
      ))}
    </div>
  )
}

/** Unknown only if all of it is. */
function sumOf(values: (number | null | undefined)[]): number | null {
  const known = values.filter((value) => value != null)
  return known.length === 0 ? null : known.reduce((sum, value) => sum + value, 0)
}

/** The top of the scale: a round number, and half of it is one too. */
export function roundUp(highest: number): number {
  const size = 10 ** Math.floor(Math.log10(Math.max(highest, 1)))
  const steps = [2, 4, 6, 8, 10, 20]
  return size * (steps.find((step) => step * size >= highest) ?? 20)
}

/** The days that get a date below them: at most five, evenly apart. */
export function ticks(days: number): number[] {
  const step = Math.max(1, Math.ceil(days / 5))
  const first = Math.floor(((days - 1) % step) / 2)
  return Array.from({ length: days }, (_, index) => index).filter(
    (index) => index >= first && (index - first) % step === 0,
  )
}
