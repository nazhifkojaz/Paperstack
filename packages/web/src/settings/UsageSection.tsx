import { useQuery } from '@tanstack/react-query'
import type { Account } from 'api-client'
import type { ReactNode } from 'react'
import { countOf } from '@/library/papers'
import { creditsQuery, meQuery } from '@/queries'
import { accountQuery } from '@/settings/queries'

export function UsageSection() {
  const credits = useQuery(creditsQuery).data
  const account = useQuery(accountQuery).data
  const tier = useQuery(meQuery).data?.tier
  return (
    <div className="flex flex-col gap-5">
      <dl className="grid gap-x-8 gap-y-5 sm:grid-cols-3">
        <Entry name="Credits today">
          {credits &&
            (credits.credits_total < 0
              ? 'No limit'
              : `${Math.max(0, Math.floor(credits.credits_remaining))} of ${credits.credits_total} left`)}
        </Entry>
        <Entry name="Files">
          {account && `${countOf(account.files, 'paper')}, ${sizeOf(account)}`}
        </Entry>
        <Entry name="Plan">{tier && (tier === 'paid' ? 'Paid' : 'Free')}</Entry>
      </dl>
      {account && isAlmostFull(account) && (
        <p>
          Your storage is almost full. When it is, you can still read and mark everything, but
          not add files. Deleting papers makes room.
        </p>
      )}
      <p className="text-soft">
        Credits refill at midnight UTC. Models on your own keys don’t use them.
      </p>
    </div>
  )
}

function Entry({ name, children }: { name: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-soft">{name}</dt>
      <dd className="min-h-6 font-mono text-[0.9375rem]">{children}</dd>
    </div>
  )
}

function sizeOf({ bytes, bytes_limit: limit }: Account): string {
  return limit == null ? asSize(bytes) : `${asSize(bytes)} of ${asSize(limit)}`
}

function isAlmostFull({ bytes, bytes_limit: limit }: Account): boolean {
  return limit != null && bytes > 0.9 * limit
}

/** Decimal, like file managers and storage bills count. */
export function asSize(bytes: number): string {
  if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(1).replace(/\.0$/, '')} GB`
  return `${bytes === 0 ? 0 : Math.max(1, Math.round(bytes / 1e6))} MB`
}
