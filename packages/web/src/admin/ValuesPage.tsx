import { useQuery } from '@tanstack/react-query'
import { type AdminSettingEntry, updateSettings } from 'api-client'
import { type ReactNode, useId, useState } from 'react'
import { ask, messageOf } from '@/api'
import { Loaded, PageHead, Tag } from '@/admin/parts'
import { useAdminChange, valuesQuery } from '@/admin/queries'
import { Button } from '@/ui/Button'
import { Problem } from '@/ui/Field'

/** Numbers stay as typed until they are saved, or an empty field would turn into 0. */
type Typed = Record<string, string | boolean>

export function ValuesPage() {
  const values = useQuery(valuesQuery)
  return (
    <>
      <PageHead
        title="Settings"
        about="Values that normally come from the server’s own settings. What you change here counts from the next request, until you reset it. Keys and passwords aren’t here."
      />
      <Loaded query={values}>{(entries) => <Values entries={entries} />}</Loaded>
    </>
  )
}

function Values({ entries }: { entries: AdminSettingEntry[] }) {
  const [typed, setTyped] = useState<Typed>({})
  const save = useAdminChange((values: Record<string, unknown>) =>
    ask(updateSettings({ body: { values } })),
  )
  const changed = entries.flatMap((entry) => {
    const text = typed[entry.key]
    if (text === undefined || String(text) === asText(entry.value)) return []
    return [{ entry, value: read(entry, text) }]
  })
  const isRight = changed.every(({ value }) => value !== null)

  function forget(keys: string[]) {
    setTyped((all) =>
      Object.fromEntries(Object.entries(all).filter(([key]) => !keys.includes(key))),
    )
  }

  function submit() {
    const values = Object.fromEntries(changed.map(({ entry, value }) => [entry.key, value]))
    save.mutate(values, { onSuccess: () => forget(Object.keys(values)) })
  }

  return (
    <form
      noValidate
      onSubmit={(event) => {
        event.preventDefault()
        if (isRight && changed.length > 0) submit()
      }}
      className="flex flex-col gap-4"
    >
      <div className="sticky top-0 z-10 flex flex-wrap items-center gap-4 bg-ground py-2">
        <Button
          look="solid"
          type="submit"
          disabled={!isRight || changed.length === 0 || save.isPending}
        >
          {changed.length > 1 ? `Save ${changed.length} changes` : 'Save'}
        </Button>
        <p role="status">{save.isSuccess && changed.length === 0 && 'Saved'}</p>
        {save.isError && <Problem>{messageOf(save.error)}</Problem>}
      </div>
      <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {entries.map((entry) => (
          <Value
            key={entry.key}
            entry={entry}
            typed={typed[entry.key]}
            onType={(value) => setTyped((all) => ({ ...all, [entry.key]: value }))}
            onReset={() =>
              save.mutate({ [entry.key]: null }, { onSuccess: () => forget([entry.key]) })
            }
          />
        ))}
      </ul>
    </form>
  )
}

type ValueProps = {
  entry: AdminSettingEntry
  typed: string | boolean | undefined
  onType: (value: string | boolean) => void
  onReset: () => void
}

function Value({ entry, typed, onType, onReset }: ValueProps) {
  const id = useId()
  const now = typed ?? (entry.type === 'bool' ? entry.value === true : asText(entry.value))
  const isWrong = typed !== undefined && read(entry, typed) === null
  const usual =
    entry.type === 'bool' ? (entry.default === true ? 'on' : 'off') : asText(entry.default)
  const range = rangeOf(entry)
  const field = { id, 'aria-describedby': `${id}-note` }

  let control: ReactNode
  if (typeof now === 'boolean') {
    control = (
      <input
        {...field}
        type="checkbox"
        checked={now}
        onChange={({ target }) => onType(target.checked)}
        className="size-4.5 accent-stamp"
      />
    )
  } else if (entry.choices) {
    control = (
      <select
        {...field}
        value={now}
        onChange={({ target }) => onType(target.value)}
        className="h-11 border-b border-soft bg-stock pr-2"
      >
        {entry.choices.map((choice) => (
          <option key={choice}>{choice}</option>
        ))}
      </select>
    )
  } else {
    control = (
      <input
        {...field}
        type={isNumber(entry) ? 'number' : 'text'}
        inputMode={isNumber(entry) ? 'decimal' : undefined}
        step={entry.type === 'int' ? 1 : 'any'}
        min={entry.minimum ?? undefined}
        max={entry.maximum ?? undefined}
        aria-invalid={isWrong}
        value={now}
        onChange={({ target }) => onType(target.value)}
        className="h-11 w-32 border-b border-soft bg-transparent px-1 font-mono"
      />
    )
  }

  return (
    <li className="card flex flex-col gap-2 p-4">
      <div className="flex items-start justify-between gap-3">
        <label htmlFor={id} className="font-medium">
          {entry.label}
        </label>
        {entry.is_overridden && <Tag isBad>Changed</Tag>}
      </div>
      <p className="flex-1">{entry.description}</p>
      <p className="font-mono text-[0.8125rem] wrap-anywhere text-soft">{entry.key}</p>
      <div className="flex min-h-11 items-center justify-between gap-3">
        {control}
        {entry.is_overridden && (
          <Button look="link" aria-label={`Reset ${entry.label}`} onClick={onReset}>
            Reset
          </Button>
        )}
      </div>
      {range && <Place range={range} usual={Number(entry.default)} now={Number(now)} />}
      <p id={`${id}-note`} aria-live="polite" className="text-[0.8125rem] text-soft">
        Usually {usual}.{' '}
        {range && (
          <span className={isWrong ? 'text-stamp' : ''}>
            {entry.type === 'int' ? 'A whole number from' : 'From'} {range[0]} to {range[1]}.
          </span>
        )}
      </p>
    </li>
  )
}

type PlaceProps = { range: [number, number]; usual: number; now: number }

/** Where a value is between the lowest and the highest one, and how far from usual. */
function Place({ range: [low, high], usual, now }: PlaceProps) {
  const place = (value: number) =>
    Math.min(100, Math.max(0, ((value - low) / (high - low)) * 100))
  const [from, to] = [place(usual), place(now)]
  return (
    <div aria-hidden className="relative my-1 h-1 bg-rule">
      <div
        className="absolute h-1 bg-stamp"
        style={{ left: `${Math.min(from, to)}%`, width: `${Math.abs(from - to)}%` }}
      />
      <div className="absolute -top-1 h-3 w-px bg-soft" style={{ left: `${from}%` }} />
      <div
        className="absolute -top-1 h-3 w-1 -translate-x-1/2 bg-ink"
        style={{ left: `${to}%` }}
      />
    </div>
  )
}

const isNumber = ({ type }: AdminSettingEntry) => type === 'int' || type === 'float'

function rangeOf({ minimum, maximum }: AdminSettingEntry): [number, number] | null {
  return minimum != null && maximum != null && minimum < maximum ? [minimum, maximum] : null
}

function asText(value: unknown): string {
  return typeof value === 'string' ? value : JSON.stringify(value)
}

/** The value to save, or null if it isn't one. */
export function read(entry: AdminSettingEntry, typed: string | boolean) {
  if (typeof typed === 'boolean' || !isNumber(entry)) return typed
  const value = typed.trim() === '' ? NaN : Number(typed)
  const isRight =
    (entry.type === 'int' ? Number.isInteger(value) : Number.isFinite(value)) &&
    value >= (entry.minimum ?? -Infinity) &&
    value <= (entry.maximum ?? Infinity)
  return isRight ? value : null
}
