import { useQuery } from '@tanstack/react-query'
import { DayChart } from '@/admin/DayChart'
import { amount } from '@/admin/format'
import { Figure, Figures, Loaded, PageHead, Section } from '@/admin/parts'
import { modelUsageQuery, overviewQuery, topUsersQuery, usageQuery } from '@/admin/queries'
import {
  CallsChart,
  FeatureTable,
  ModelTable,
  PeopleTable,
  TokensChart,
  WindowPicker,
} from '@/admin/usage'
import { dashboardRoute } from '@/router'

export function DashboardPage() {
  const { days = 7 } = dashboardRoute.useSearch()
  const overview = useQuery(overviewQuery)
  const usage = useQuery(usageQuery(days))
  const models = useQuery(modelUsageQuery(days))
  const people = useQuery(topUsersQuery(days))

  return (
    <>
      <PageHead
        title="Dashboard"
        about="Who uses Paperstack, which models do the work, and how much they read and write. Days are in UTC."
      >
        <WindowPicker days={days} />
      </PageHead>

      <Loaded query={overview}>
        {(now) => (
          <Figures>
            <Figure
              name="Accounts"
              value={amount(now.total_users)}
              note={`${amount(now.signups_7d)} new this week`}
            />
            <Figure name="New in 30 days" value={amount(now.signups_30d)} />
            <Figure
              name="Active today"
              value={amount(now.active_users_today)}
              note="used a model"
            />
            <Figure
              name="Calls today"
              value={amount(now.events_today)}
              note={`${amount(now.errors_today)} failed`}
              isBad={now.errors_today > 0}
            />
            <Figure
              name="Input today"
              value={amount(now.tokens_in_today)}
              note={`${amount(now.tokens_cached_today)} from cache`}
            />
            <Figure name="Output today" value={amount(now.tokens_out_today)} note="tokens" />
          </Figures>
        )}
      </Loaded>

      <Section title="Use">
        <Loaded query={usage}>
          {({ series, features }) => (
            <>
              <div className="grid gap-4 lg:grid-cols-2">
                <CallsChart
                  days={series.map(({ date, events, errors }) => ({
                    date,
                    calls: events,
                    errors,
                  }))}
                />
                <TokensChart days={series} />
              </div>
              <FeatureTable rows={features} days={days} />
            </>
          )}
        </Loaded>
      </Section>

      <Section title="Models" about="We pay for calls on our own keys. Users pay for theirs.">
        <Loaded query={models}>{(rows) => <ModelTable rows={rows} days={days} />}</Loaded>
      </Section>

      <Section title="People" about="Those who used the most tokens come first.">
        <Loaded query={usage}>
          {({ growth, activity }) => (
            <div className="grid gap-4 lg:grid-cols-3">
              <DayChart
                title="New accounts"
                days={growth.map(({ date }) => date)}
                series={[
                  {
                    name: 'Accounts',
                    color: 'var(--series-1)',
                    values: growth.map(({ signups }) => signups),
                  },
                ]}
              />
              <DayChart
                title="Papers added"
                days={activity.map(({ date }) => date)}
                series={[
                  {
                    name: 'Papers',
                    color: 'var(--series-1)',
                    values: activity.map(({ pdfs }) => pdfs),
                  },
                ]}
              />
              <DayChart
                title="Chat messages"
                days={activity.map(({ date }) => date)}
                series={[
                  {
                    name: 'Messages',
                    color: 'var(--series-1)',
                    values: activity.map(({ chat_messages }) => chat_messages),
                  },
                ]}
              />
            </div>
          )}
        </Loaded>
        <Loaded query={people}>{(rows) => <PeopleTable rows={rows} days={days} />}</Loaded>
      </Section>
    </>
  )
}
