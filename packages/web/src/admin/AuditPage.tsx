import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import type { AdminAuditEntry } from 'api-client'
import { localTime } from '@/admin/format'
import { Loaded, PageHead, Pages } from '@/admin/parts'
import { auditQuery } from '@/admin/queries'
import { auditRoute } from '@/router'

const ACTIONS: Record<string, string> = {
  'model.create': 'Added a model',
  'model.update': 'Changed a model',
  'model.delete': 'Removed a model',
  'model.reorder': 'Changed the order of the models',
  'tier_quota.update': 'Changed the daily budgets',
  'user.update': 'Changed an account',
  'user.reset_quota': 'Gave someone their credits back',
  'setting.update': 'Changed settings',
  'files.copy_start': 'Started copying papers to our storage',
  'files.copy_stop': 'Stopped copying papers to our storage',
  'job.retry': 'Tried a failed job again',
  'job.forget': 'Removed a failed job from the list',
}

export function AuditPage() {
  const { page = 1 } = auditRoute.useSearch()
  const audit = useQuery(auditQuery(page))
  return (
    <>
      <PageHead title="Audit" about="Every change that an admin made on these pages." />
      <Loaded query={audit}>
        {({ entries, total }) => (
          <>
            {total === 0 && <p>Nobody has changed anything yet.</p>}
            {entries.length > 0 && (
              <ol className="card max-w-3xl divide-y divide-rule px-5">
                {entries.map((entry) => (
                  <Entry key={entry.id} entry={entry} />
                ))}
              </ol>
            )}
            <Pages page={page} total={total} newer="Newer changes" older="Older changes" />
          </>
        )}
      </Loaded>
    </>
  )
}

function Entry({ entry }: { entry: AdminAuditEntry }) {
  return (
    <li className="flex flex-col gap-1 py-3">
      <div className="flex flex-wrap justify-between gap-x-4">
        <p className="font-medium">{ACTIONS[entry.action] ?? entry.action}</p>
        <time dateTime={entry.created_at} className="text-soft">
          {localTime(entry.created_at)}
        </time>
      </div>
      <p className="wrap-anywhere text-soft">
        {entry.actor_email ?? 'An account that was deleted'}
        {entry.target_id && ', '}
        {entry.target_id && <Target entry={entry} id={entry.target_id} />}
      </p>
      <ul>
        {/* The order is stored as ids, which tell nobody anything. */}
        {entry.action !== 'model.reorder' &&
          differences(entry).map(({ name, text }) => (
            <li key={name} className="font-mono wrap-anywhere">
              {name}: {text}
            </li>
          ))}
      </ul>
    </li>
  )
}

function Target({ entry, id }: { entry: AdminAuditEntry; id: string }) {
  if (entry.target_type !== 'user') return <span className="font-mono">{id}</span>
  return (
    <Link
      to="/admin/dashboard/people/$userId"
      params={{ userId: id }}
      className="underline underline-offset-3 hover:no-underline"
    >
      account {id.slice(0, 8)}
    </Link>
  )
}

/** What the change did, field by field. Something new or removed has only one side. */
export function differences({ before, after }: Pick<AdminAuditEntry, 'before' | 'after'>) {
  const [old, now] = [fieldsOf(before), fieldsOf(after)]
  const names = [...new Set([...Object.keys(old ?? {}), ...Object.keys(now ?? {})])]
  return names.flatMap((name) => {
    const [from, to] = [asText(old?.[name]), asText(now?.[name])]
    if (!old || !now) return [{ name, text: old ? from : to }]
    return from === to ? [] : [{ name, text: `${from} → ${to}` }]
  })
}

function fieldsOf(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null ? { ...value } : null
}

function asText(value: unknown): string {
  if (value == null || value === '') return 'not set'
  return typeof value === 'string' ? value : JSON.stringify(value)
}
