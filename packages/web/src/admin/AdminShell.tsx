import { useQuery } from '@tanstack/react-query'
import { Link, Outlet } from '@tanstack/react-router'
import { catalogQuery, jobsQuery, peopleQuery, valuesQuery } from '@/admin/queries'
import { doubtAbout, useLists } from '@/admin/upstream'

/** Around every page of the console: where to go, and what isn't as usual. */
export function AdminShell() {
  const models = useQuery(catalogQuery).data
  const people = useQuery(peopleQuery('', 1, 1)).data
  const changed = useQuery(valuesQuery).data?.filter((entry) => entry.is_overridden)

  return (
    <div className="lg:grid lg:grid-cols-[14rem_minmax(0,1fr)]">
      <nav
        aria-label="Admin"
        className="focus-on-dark flex gap-1 overflow-x-auto bg-chrome p-2 text-on-chrome lg:sticky lg:top-0 lg:h-dvh lg:flex-col lg:px-4 lg:py-6"
      >
        <p className="hidden px-3 pb-4 font-serif text-[1.75rem] leading-none lg:block">
          Admin
        </p>
        <Link to="/admin/dashboard" className="rail-link">
          Dashboard
        </Link>
        <Link to="/admin/models" className="rail-link">
          Models <Count>{models?.length}</Count>
        </Link>
        <Link to="/admin/tiers" className="rail-link">
          Tiers
        </Link>
        <Link to="/admin/users" className="rail-link">
          Users <Count>{people?.total}</Count>
        </Link>
        <Link to="/admin/settings" className="rail-link">
          Settings <Count>{changed?.length}</Count>
        </Link>
        <Link to="/admin/audit" className="rail-link">
          Audit
        </Link>
        <Link to="/admin/jobs" className="rail-link">
          Jobs
        </Link>
        <Link to="/admin/files" className="rail-link">
          Files
        </Link>
        <Link
          to="/"
          activeOptions={{ exact: true }}
          className="rail-link whitespace-nowrap lg:mt-auto"
        >
          Back to your library
        </Link>
      </nav>
      <main id="main" className="flex min-w-0 flex-col gap-8 px-4 pt-6 pb-16 sm:px-8">
        <Unusual />
        <Outlet />
      </main>
    </div>
  )
}

function Count({ children }: { children: number | undefined }) {
  return children ? <span className="font-mono font-normal">{children}</span> : null
}

/** What differs from how the server was set up. Nothing else shows it, because these
 *  values are in the database and not in the code. */
function Unusual() {
  const models = useQuery(catalogQuery).data
  const values = useQuery(valuesQuery).data
  const failed = useQuery(jobsQuery).data?.failed
  const lists = useLists()
  const fallback = lists.opencode?.global_fallback

  const changed = values?.filter((entry) => entry.is_overridden) ?? []
  const off = models?.filter(({ enabled }) => !enabled) ?? []
  const doubt = fallback && doubtAbout({ provider: 'opencode', id: fallback }, lists)
  const facts = [
    failed && `Jobs in the background that failed: ${failed}`,
    changed.length > 0 && `Changed settings: ${changed.map(({ key }) => key).join(', ')}`,
    off.length > 0 && `Models that are off: ${off.map(({ label }) => label).join(', ')}`,
    lists.opencode &&
      !fallback &&
      'There is no fallback for all models, so some have nothing to fall back on.',
    doubt && `The fallback for all models, ${fallback}: ${doubt.why}`,
  ].filter((fact) => typeof fact === 'string')

  if (facts.length === 0) return null
  return (
    <aside aria-label="Not as usual" className="border-l-2 border-stamp pl-3">
      <ul>
        {facts.map((fact) => (
          <li key={fact} className="wrap-anywhere">
            {fact}
          </li>
        ))}
      </ul>
    </aside>
  )
}
