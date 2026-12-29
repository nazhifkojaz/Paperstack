import type { HighlightColor } from 'api-client'
import { type SubmitEvent, useState } from 'react'
import { messageOf } from '@/api'
import { useModel } from '@/credits'
import { type AutoHighlighting, MOST_PAGES, readPages } from '@/reader/autoHighlight'
import { Swatch } from '@/reader/Toolbar'
import { ModelLine } from '@/settings/ModelLine'
import { Button } from '@/ui/Button'
import { Problem } from '@/ui/Field'

type Props = { auto: AutoHighlighting; colors: HighlightColor[]; pageCount: number }

/** Lets a model highlight the key passages. */
export function AutoHighlight({ auto, colors, pageCount }: Props) {
  const { running, latest, start, cancel } = auto
  const [isOpen, setIsOpen] = useState(false)

  if (running) {
    return (
      <p className="rounded-card border border-rule px-4 py-3">
        Highlights appear below as they are found. You can keep reading, or close the paper.
      </p>
    )
  }
  if (isOpen) {
    return (
      <Setup
        auto={auto}
        colors={colors}
        pageCount={pageCount}
        onClose={() => {
          setIsOpen(false)
          start.reset()
        }}
        onStarted={() => setIsOpen(false)}
      />
    )
  }
  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center justify-between gap-3">
        <span>
          {latest?.status === 'cancelled'
            ? 'Stopped. What it had found is kept.'
            : 'Mark the key passages for me'}
        </span>
        <Button onClick={() => setIsOpen(true)}>Auto-highlight</Button>
      </div>
      {latest?.status === 'failed' && (
        <Problem>{latest.error_message ?? 'That didn’t work. Try again.'}</Problem>
      )}
      {cancel.isError && <Problem>{messageOf(cancel.error)}</Problem>}
    </div>
  )
}

/** The kinds of passages it can look for, by the colours they get. */
const KINDS = ['findings', 'methods', 'definitions', 'limitations', 'background']

const TIERS = {
  quick: ['Quick', 'Marks the passages that look most important.'],
  thorough: ['Thorough', 'Goes through all the pages. It takes longer and costs more.'],
} as const

type Tier = keyof typeof TIERS

type SetupProps = Props & { onClose: () => void; onStarted: () => void }

function Setup({ auto, colors, pageCount, onClose, onStarted }: SetupProps) {
  const { runs, start } = auto
  const [tier, setTier] = useState<Tier>('quick')
  const [kinds, setKinds] = useState(() => new Set(KINDS.slice(0, 4)))
  const [typed, setTyped] = useState(`1-${Math.min(pageCount, MOST_PAGES)}`)
  const model = useModel('analysis')

  const pages = readPages(typed, pageCount)
  const isTooLong = pages !== null && pages.length > MOST_PAGES
  const categories = KINDS.filter((kind) => kinds.has(kind))
  const canStart = pages !== null && !isTooLong && categories.length > 0 && !model.isOut

  const replaces = runs?.some(
    (run) =>
      run.annotation_set_id &&
      run.pages.join() === pages?.join() &&
      run.categories.toSorted().join() === categories.toSorted().join(),
  )

  function submit(event: SubmitEvent) {
    event.preventDefault()
    if (canStart) start.mutate({ tier, categories, pages }, { onSuccess: onStarted })
  }

  return (
    <form
      aria-label="Auto-highlight"
      onSubmit={submit}
      className="flex flex-col gap-2.5 rounded-card border border-rule px-4 py-3.5"
    >
      <h2 className="text-[0.9375rem] font-semibold">Auto-highlight this paper</h2>
      <div role="group" aria-label="How" className="flex rounded-card border border-soft">
        {(Object.keys(TIERS) as Tier[]).map((name) => (
          <button
            key={name}
            type="button"
            aria-pressed={tier === name}
            onClick={() => setTier(name)}
            className="min-h-11 flex-1 hover:bg-stock-raised aria-pressed:bg-ink aria-pressed:text-stock"
          >
            {TIERS[name][0]}
          </button>
        ))}
      </div>
      <p className="text-soft">{TIERS[tier][1]}</p>
      <fieldset className="flex flex-wrap">
        <legend className="sr-only">What to look for</legend>
        {colors
          .filter(({ color }) => KINDS.includes(color))
          .map(({ color, label }) => (
            <label key={color} className="flex min-h-11 flex-[1_1_46%] items-center gap-2">
              <input
                type="checkbox"
                checked={kinds.has(color)}
                onChange={({ target }) => {
                  const next = new Set(kinds)
                  if (target.checked) next.add(color)
                  else next.delete(color)
                  setKinds(next)
                }}
                className="size-4.5 accent-stamp"
              />
              <Swatch color={color} className="size-3.5" />
              {label}
            </label>
          ))}
      </fieldset>
      <label className="flex items-center gap-2">
        Pages
        <input
          value={typed}
          aria-invalid={!pages || isTooLong}
          onChange={(event) => setTyped(event.target.value)}
          className="h-11 w-28 border-b border-soft bg-transparent px-1 font-mono text-[0.9375rem]"
        />
      </label>
      {!pages && <Problem>{`Write pages like 1-4, 9. The last one is ${pageCount}.`}</Problem>}
      {isTooLong && <Problem>{`${MOST_PAGES} pages at once is the most.`}</Problem>}
      {replaces && <p>This replaces the highlights from last time, with any notes on them.</p>}
      {start.isError && <Problem>{messageOf(start.error)}</Problem>}
      <div className="flex items-center gap-2">
        <Button look="solid" type="submit" disabled={!canStart || start.isPending}>
          Start
        </Button>
        <Button look="quiet" onClick={onClose}>
          Not now
        </Button>
      </div>
      <ModelLine kind="analysis" />
    </form>
  )
}
