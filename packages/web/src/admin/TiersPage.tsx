import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { type TierQuotaEntry, updateTierQuotas } from 'api-client'
import { useState } from 'react'
import { ask, messageOf } from '@/api'
import { Loaded, PageHead } from '@/admin/parts'
import { budgetsQuery, useAdminChange } from '@/admin/queries'
import { Button } from '@/ui/Button'
import { Field, Problem } from '@/ui/Field'

type Tier = TierQuotaEntry['tier']

const FEATURE = 'daily_credits'
const NO_LIMIT = -1
const TIERS: { tier: Tier; name: string; usual: number }[] = [
  { tier: 'free', name: 'Free accounts', usual: 200 },
  { tier: 'paid', name: 'Paid accounts', usual: 2000 },
]

export function TiersPage() {
  const budgets = useQuery(budgetsQuery)
  return (
    <>
      <PageHead
        title="Tiers"
        about="How many credits an account gets each day for our models. 1,000 tokens cost one credit, times the rate of the model. Models on someone’s own key cost no credits."
      />
      <Loaded query={budgets}>{(entries) => <Budgets entries={entries} />}</Loaded>
      <p className="max-w-prose">
        A new budget counts from the next reset, at 00:00 UTC. To give someone their credits
        back right away, go to{' '}
        <Link to="/admin/users" className="underline underline-offset-3 hover:no-underline">
          Users
        </Link>
        .
      </p>
    </>
  )
}

function Budgets({ entries }: { entries: TierQuotaEntry[] }) {
  // Only what was typed. The rest keeps following the server.
  const [typed, setTyped] = useState<Partial<Record<Tier, string>>>({})
  const limits = new Map(
    entries
      .filter(({ feature }) => feature === FEATURE)
      .map((one) => [one.tier, one.daily_limit]),
  )
  const save = useAdminChange(
    (quotas: TierQuotaEntry[]) => ask(updateTierQuotas({ body: { quotas } })),
    () => setTyped({}),
  )

  const changes = TIERS.flatMap(({ tier }) => {
    const text = typed[tier]
    if (text === undefined || text === String(limits.get(tier))) return []
    return [{ tier, feature: FEATURE, daily_limit: text.trim() === '' ? NaN : Number(text) }]
  })
  const isRight = changes.every(({ daily_limit: n }) => Number.isInteger(n) && n >= NO_LIMIT)

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault()
        if (isRight && changes.length > 0) save.mutate(changes)
      }}
      className="card flex max-w-xl flex-col gap-6 p-6"
    >
      {TIERS.map(({ tier, name, usual }) => {
        const text = typed[tier] ?? String(limits.get(tier) ?? 0)
        const isUnlimited = text === String(NO_LIMIT)
        return (
          <div key={tier} className="flex flex-col">
            <Field
              label={`${name}, credits per day`}
              type="number"
              inputMode="numeric"
              min={0}
              step={1}
              required={!isUnlimited}
              disabled={isUnlimited}
              value={isUnlimited ? '' : text}
              onChange={(event) => setTyped({ ...typed, [tier]: event.target.value })}
            />
            <label className="flex min-h-11 items-center gap-2 self-start">
              <input
                type="checkbox"
                aria-label={`No limit for ${name.toLowerCase()}`}
                checked={isUnlimited}
                onChange={({ target }) =>
                  setTyped({ ...typed, [tier]: String(target.checked ? NO_LIMIT : usual) })
                }
                className="size-4.5 accent-stamp"
              />
              No limit
            </label>
          </div>
        )
      })}
      {save.isError && <Problem>{messageOf(save.error)}</Problem>}
      <div className="flex items-center gap-4">
        <Button
          look="solid"
          type="submit"
          disabled={!isRight || changes.length === 0 || save.isPending}
        >
          Save
        </Button>
        <p role="status">{save.isSuccess && changes.length === 0 && 'Saved'}</p>
      </div>
    </form>
  )
}
