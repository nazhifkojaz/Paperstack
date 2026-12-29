import { Link, useNavigate } from '@tanstack/react-router'
import type {
  DashboardFeatureUsage,
  DashboardModelKeyModeRow,
  DashboardModelRow,
  DashboardTopUserRow,
  DaysWindow,
} from 'api-client'
import { DayChart, type Series } from '@/admin/DayChart'
import { amount, featureName, providerName } from '@/admin/format'
import { type Column, DataTable, Tag } from '@/admin/parts'
import type { WindowSearch } from '@/admin/search'

const WINDOWS: DaysWindow[] = [7, 30, 90]

const searchFor = (days: DaysWindow): WindowSearch => (days === 7 ? {} : { days })

/** How far back the numbers on this page go. */
export function WindowPicker({ days }: { days: DaysWindow }) {
  const navigate = useNavigate()
  return (
    <div role="group" aria-label="How far back" className="flex border border-ink">
      {WINDOWS.map((window) => (
        <button
          key={window}
          type="button"
          aria-pressed={window === days}
          onClick={() => void navigate({ to: '.', search: searchFor(window), replace: true })}
          className="min-h-11 px-4 font-medium hover:bg-stock-raised aria-pressed:bg-ink aria-pressed:text-stock"
        >
          {window} days
        </button>
      ))}
    </div>
  )
}

type Tokens = {
  input_tokens?: number | null
  output_tokens?: number | null
  cached_tokens?: number | null
}
type Day = Tokens & { date: string }

export function CallsChart({
  days,
}: {
  days: { date: string; calls: number; errors: number }[]
}) {
  return (
    <DayChart
      title="Calls"
      days={days.map(({ date }) => date)}
      series={[
        {
          name: 'Answered',
          color: 'var(--series-1)',
          values: days.map(({ calls, errors }) => calls - errors),
        },
        { name: 'Failed', color: 'var(--stamp)', values: days.map(({ errors }) => errors) },
      ]}
    />
  )
}

/** Providers count what they had in their cache as part of the input, so it is taken
 *  out here. Otherwise a bar would show it twice. */
export function newInput({ input_tokens, cached_tokens }: Tokens): number | null {
  return input_tokens == null ? null : input_tokens - (cached_tokens ?? 0)
}

export function TokensChart({ days }: { days: Day[] }) {
  const series: [Series, ...Series[]] = [
    { name: 'New input', color: 'var(--series-1)', values: days.map(newInput) },
    {
      name: 'Input from cache',
      color: 'var(--series-3)',
      values: days.map(({ cached_tokens }) => cached_tokens ?? null),
    },
    {
      name: 'Output',
      color: 'var(--series-2)',
      values: days.map(({ output_tokens }) => output_tokens ?? null),
    },
  ]
  return <DayChart title="Tokens" days={days.map(({ date }) => date)} series={series} />
}

function tokenColumns<Row extends Tokens>(): Column<Row>[] {
  return [
    { name: 'Input', value: (row) => row.input_tokens, format: amount },
    { name: 'From cache', value: (row) => row.cached_tokens, format: amount },
    { name: 'Output', value: (row) => row.output_tokens, format: amount },
  ]
}

type TableProps<Row> = { rows: Row[]; days: DaysWindow }

const link = 'wrap-anywhere underline-offset-3 hover:underline'

export function FeatureTable({ rows, days }: TableProps<DashboardFeatureUsage>) {
  return (
    <DataTable
      name={`Features, last ${days} days`}
      rows={rows}
      rowKey={({ feature }) => feature}
      empty="Nothing used a model in this time."
      columns={[
        {
          name: 'Feature',
          value: ({ feature }) => featureName(feature),
          show: ({ feature }) => (
            <Link
              to="/admin/dashboard/features/$feature"
              params={{ feature }}
              search={searchFor(days)}
              className={link}
            >
              {featureName(feature)}
            </Link>
          ),
        },
        { name: 'Calls', value: ({ events }) => events, format: amount },
        ...tokenColumns<DashboardFeatureUsage>(),
      ]}
    />
  )
}

/** Who pays the provider for these calls. */
const payer = (keyMode: string) => (keyMode === 'app' ? 'Us' : 'The user')

export function ModelTable({ rows, days }: TableProps<DashboardModelRow>) {
  return (
    <DataTable
      name={`Models, last ${days} days`}
      rows={rows}
      rowKey={({ provider, model, key_mode }) => `${provider} ${model} ${key_mode}`}
      empty="No model was used in this time."
      columns={[
        {
          name: 'Model',
          value: ({ model }) => model,
          show: ({ provider, model }) => (
            <Link
              to="/admin/dashboard/models/$provider/$"
              params={{ provider, _splat: model }}
              search={searchFor(days)}
              className={link}
            >
              {model}
            </Link>
          ),
        },
        { name: 'Provider', value: ({ provider }) => providerName(provider) },
        { name: 'Paid by', value: ({ key_mode }) => payer(key_mode) },
        { name: 'Calls', value: ({ requests }) => requests, format: amount },
        {
          name: 'Failed',
          value: ({ errors }) => errors,
          format: amount,
          show: ({ errors }) => (errors > 0 ? <Tag isBad>{errors}</Tag> : 0),
        },
        ...tokenColumns<DashboardModelRow>(),
        {
          name: 'Seconds per call',
          value: ({ avg_latency_ms: ms }) => (ms == null ? null : Math.round(ms / 100) / 10),
          format: (seconds) => seconds?.toFixed(1) ?? '—',
        },
      ]}
    />
  )
}

export function KeyTable({ rows, days }: TableProps<DashboardModelKeyModeRow>) {
  return (
    <DataTable
      name={`Who paid, last ${days} days`}
      rows={rows}
      rowKey={({ key_mode }) => key_mode}
      empty="No calls in this time."
      columns={[
        { name: 'Paid by', value: ({ key_mode }) => payer(key_mode) },
        { name: 'Calls', value: ({ requests }) => requests, format: amount },
        ...tokenColumns<DashboardModelKeyModeRow>(),
      ]}
    />
  )
}

type Person = { user_id?: string | null; display_name?: string | null; email?: string | null }

/** Work that the app did by itself has no user. Some users have neither a name nor an
 *  email address. */
export function personName({ user_id, display_name, email }: Person): string {
  return user_id ? (display_name ?? email ?? 'Someone without a name') : 'Background work'
}

export function PeopleTable({ rows, days }: TableProps<DashboardTopUserRow>) {
  return (
    <DataTable
      name={`People, last ${days} days`}
      rows={rows}
      rowKey={({ user_id }) => user_id ?? 'system'}
      empty="Nobody used a model in this time."
      columns={[
        {
          name: 'Person',
          value: personName,
          show: (person) => (
            <Link
              to="/admin/dashboard/people/$userId"
              params={{ userId: person.user_id ?? 'system' }}
              search={searchFor(days)}
              className={link}
            >
              {personName(person)}
            </Link>
          ),
        },
        { name: 'Email', value: ({ email }) => email },
        { name: 'Calls', value: ({ events }) => events, format: amount },
        ...tokenColumns<DashboardTopUserRow>(),
        { name: 'All tokens', value: ({ total_tokens }) => total_tokens, format: amount },
      ]}
    />
  )
}
