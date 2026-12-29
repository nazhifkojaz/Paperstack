import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import type { ReactNode } from 'react'
import { DayChart } from '@/admin/DayChart'
import { amount, duration, featureName, isFeature, percent, providerName } from '@/admin/format'
import { Figure, Figures, Loaded, PageHead, Section } from '@/admin/parts'
import { type Feature, featureQuery, oneModelQuery, oneUserQuery } from '@/admin/queries'
import type { WindowSearch } from '@/admin/search'
import {
  CallsChart,
  FeatureTable,
  KeyTable,
  ModelTable,
  PeopleTable,
  personName,
  TokensChart,
  WindowPicker,
} from '@/admin/usage'
import { featureRoute, oneModelRoute, oneUserRoute } from '@/router'

type HeadProps = { title: string; about: ReactNode; days: 7 | 30 | 90 }

function Head({ title, about, days }: HeadProps) {
  return (
    <div className="flex flex-col items-start gap-3">
      <Link
        to="/admin/dashboard"
        search={({ days }: WindowSearch) => (days ? { days } : {})}
        className="underline underline-offset-3 hover:no-underline"
      >
        Back to the dashboard
      </Link>
      <div className="w-full">
        <PageHead title={title} about={about}>
          <WindowPicker days={days} />
        </PageHead>
      </div>
    </div>
  )
}

/** What a model was used for by the app. */
export function FeaturePage() {
  const { feature } = featureRoute.useParams()
  return isFeature(feature) ? (
    <FeatureUse feature={feature} />
  ) : (
    <p>Paperstack doesn’t have this feature.</p>
  )
}

function FeatureUse({ feature }: { feature: Feature }) {
  const { days = 7 } = featureRoute.useSearch()
  const usage = useQuery(featureQuery(feature, days))
  return (
    <>
      <Head
        title={featureName(feature)}
        about="Every call to a model for this feature."
        days={days}
      />
      <Loaded query={usage}>
        {(one) => (
          <>
            <Figures>
              <Calls calls={one.events} errors={one.errors} />
              <Figure name="People" value={amount(one.distinct_users)} />
              <TokenFigures {...one} />
              <Figure name="Time per call" value={duration(one.avg_latency_ms)} />
            </Figures>
            <Section title="Use">
              <div className="grid gap-4 lg:grid-cols-2">
                <CallsChart days={one.series.map((day) => ({ ...day, calls: day.events }))} />
                <TokensChart days={one.series} />
              </div>
            </Section>
            <Section title="Models">
              <ModelTable rows={one.models} days={days} />
            </Section>
            <Section title="People" about="Those who used the most tokens for this.">
              <PeopleTable rows={one.users} days={days} />
            </Section>
          </>
        )}
      </Loaded>
    </>
  )
}

export function OneModelPage() {
  const { provider, _splat: model = '' } = oneModelRoute.useParams()
  const { days = 7 } = oneModelRoute.useSearch()
  const usage = useQuery(oneModelQuery(provider, model, days))
  return (
    <>
      <Head
        title={model}
        about={`Every call to it at ${providerName(provider)}.`}
        days={days}
      />
      <Loaded query={usage}>
        {(one) => (
          <>
            <Figures>
              <Calls calls={one.requests} errors={one.errors} />
              <Figure name="Failed" value={percent(one.error_rate)} />
              <TokenFigures {...one} />
              <Figure name="Time per call" value={duration(one.avg_latency_ms)} />
            </Figures>
            <Section title="Use">
              <div className="grid gap-4 lg:grid-cols-2">
                <CallsChart days={one.series.map((day) => ({ ...day, calls: day.requests }))} />
                <TokensChart days={one.series} />
                <DayChart
                  title="Time per call"
                  days={one.series.map(({ date }) => date)}
                  series={[
                    {
                      name: 'On average',
                      color: 'var(--series-1)',
                      values: one.series.map(({ avg_latency_ms }) => avg_latency_ms ?? null),
                    },
                  ]}
                  show={duration}
                  overall={one.avg_latency_ms ?? null}
                />
              </div>
            </Section>
            <Section title="Features">
              <FeatureTable rows={one.features} days={days} />
            </Section>
            <Section
              title="Who paid"
              about="We pay for calls on our own keys. Users pay for theirs."
            >
              <KeyTable rows={one.key_modes} days={days} />
            </Section>
          </>
        )}
      </Loaded>
    </>
  )
}

export function OneUserPage() {
  const { userId } = oneUserRoute.useParams()
  const { days = 7 } = oneUserRoute.useSearch()
  const usage = useQuery(oneUserQuery(userId, days))
  return (
    <>
      <Head
        title={usage.data ? personName(usage.data) : 'One account'}
        about={
          userId === 'system'
            ? 'Calls that the app made by itself.'
            : (usage.data?.email ?? 'Every call for this account.')
        }
        days={days}
      />
      <Loaded query={usage}>
        {(one) => (
          <>
            <Figures>
              <Calls calls={one.calls} errors={one.errors} />
              <TokenFigures {...one} />
              <Figure name="Active days" value={amount(one.active_days)} note={`of ${days}`} />
              <Figure name="Features used" value={amount(one.features_used)} />
            </Figures>
            <Section title="Use">
              <div className="grid gap-4 lg:grid-cols-2">
                <CallsChart days={one.series.map((day) => ({ ...day, calls: day.events }))} />
                <TokensChart days={one.series} />
              </div>
            </Section>
            <Section title="Features">
              <FeatureTable rows={one.features} days={days} />
            </Section>
            <Section title="Models">
              <ModelTable rows={one.models} days={days} />
            </Section>
          </>
        )}
      </Loaded>
    </>
  )
}

function Calls({ calls, errors }: { calls: number; errors: number }) {
  return (
    <Figure
      name="Calls"
      value={amount(calls)}
      note={`${amount(errors)} failed`}
      isBad={errors > 0}
    />
  )
}

type TokenProps = {
  input_tokens?: number | null
  cached_tokens?: number | null
  output_tokens?: number | null
}

function TokenFigures({ input_tokens, cached_tokens, output_tokens }: TokenProps) {
  return (
    <>
      <Figure
        name="Input"
        value={amount(input_tokens)}
        note={`${amount(cached_tokens)} from cache`}
      />
      <Figure name="Output" value={amount(output_tokens)} note="tokens" />
    </>
  )
}
