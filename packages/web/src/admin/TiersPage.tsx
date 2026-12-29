import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { type TierQuotaEntry, updateTierQuotas } from 'api-client'
import { useState } from 'react'
import { ask, messageOf } from '@/api'
import { Loaded, PageHead } from '@/admin/parts'
import { tiersQuery, useAdminChange } from '@/admin/queries'
import { Button } from '@/ui/Button'
import { Field, Problem } from '@/ui/Field'

type Tier = TierQuotaEntry['tier']
type Limit = `${Tier}/${string}`

const NO_LIMIT = -1
const TIERS: { tier: Tier; name: string }[] = [
  { tier: 'free', name: 'Free accounts' },
  { tier: 'paid', name: 'Paid accounts' },
]
const LIMITS: { feature: string; name: string; of: string; usual: Record<Tier, number> }[] = [
  {
    feature: 'daily_credits',
    name: 'Credits per day',
    of: 'credits',
    usual: { free: 200, paid: 2000 },
  },
  {
    feature: 'storage_mb',
    name: 'Storage in MB',
    of: 'storage',
    usual: { free: 1000, paid: 10_000 },
  },
]

export function TiersPage() {
  const limits = useQuery(tiersQuery)
  return (
    <>
      <PageHead
        title="Tiers"
        about="What an account gets. Credits are for our models: 1,000 tokens cost one, times the rate of the model. Models on someone’s own key cost none."
      />
      <Loaded query={limits}>{(entries) => <Limits entries={entries} />}</Loaded>
      <div className="flex max-w-prose flex-col gap-3">
        <p>
          A new number of credits counts from the next reset, at 00:00 UTC. To give someone
          their credits back right away, go to{' '}
          <Link to="/admin/users" className="underline underline-offset-3 hover:no-underline">
            Users
          </Link>
          .
        </p>
        <p>
          Storage is for the papers that we keep; 1,000 MB is 1 GB. An account that has more
          than its limit keeps everything, but can’t add files.
        </p>
      </div>
    </>
  )
}

function Limits({ entries }: { entries: TierQuotaEntry[] }) {
  // Only what was typed. The rest keeps following the server.
  const [typed, setTyped] = useState<Partial<Record<Limit, string>>>({})
  const saved = new Map(entries.map((one) => [`${one.tier}/${one.feature}`, one.daily_limit]))
  const save = useAdminChange(
    (quotas: TierQuotaEntry[]) => ask(updateTierQuotas({ body: { quotas } })),
    () => setTyped({}),
  )

  const changes = TIERS.flatMap(({ tier }) =>
    LIMITS.flatMap(({ feature }) => {
      const text = typed[`${tier}/${feature}`]
      if (text === undefined || text === String(saved.get(`${tier}/${feature}`))) return []
      return [{ tier, feature, daily_limit: text.trim() === '' ? NaN : Number(text) }]
    }),
  )
  const isRight = changes.every(({ daily_limit: n }) => Number.isInteger(n) && n >= NO_LIMIT)

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault()
        if (isRight && changes.length > 0) save.mutate(changes)
      }}
      className="card flex max-w-3xl flex-col gap-6 p-6"
    >
      {TIERS.map(({ tier, name }) => (
        <fieldset key={tier} className="grid gap-x-8 gap-y-2 sm:grid-cols-2">
          <legend className="mb-3 font-semibold">{name}</legend>
          {LIMITS.map(({ feature, name: label, of, usual }) => {
            const key = `${tier}/${feature}` as const
            const text = typed[key] ?? String(saved.get(key) ?? 0)
            const isUnlimited = text === String(NO_LIMIT)
            return (
              <div key={feature} className="flex flex-col">
                <Field
                  label={label}
                  type="number"
                  inputMode="numeric"
                  min={0}
                  step={1}
                  required={!isUnlimited}
                  disabled={isUnlimited}
                  value={isUnlimited ? '' : text}
                  onChange={(event) => setTyped({ ...typed, [key]: event.target.value })}
                />
                <label className="flex min-h-11 items-center gap-2 self-start">
                  <input
                    type="checkbox"
                    aria-label={`No limit on ${of} for ${name.toLowerCase()}`}
                    checked={isUnlimited}
                    onChange={({ target }) =>
                      setTyped({
                        ...typed,
                        [key]: String(target.checked ? NO_LIMIT : usual[tier]),
                      })
                    }
                    className="size-4.5 accent-stamp"
                  />
                  No limit
                </label>
              </div>
            )
          })}
        </fieldset>
      ))}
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
