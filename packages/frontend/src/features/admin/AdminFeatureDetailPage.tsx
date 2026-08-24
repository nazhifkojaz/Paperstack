import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
    fetchDashboardFeatureDetail,
    parseDays,
    type DashboardDays,
    type UsageFeature,
} from '@/api/admin';
import {
    ChartCard,
    Chip,
    Empty,
    ErrorNote,
    Grid,
    GridHead,
    LoadingRows,
    Mono,
    PageHead,
    Section,
    Stat,
    TableExport,
    Td,
    Th,
    Tr,
    WindowSelect,
} from './components/AdminPrimitives';
import { featureLabel } from './usageFeatures';
import { latency, num } from './format';

/**
 * Drill-down for one usage feature: KPIs, daily series, model breakdown,
 * top consumers. Reached by clicking a feature row on the dashboard; the
 * window lives in the URL (`?days=30`) so the view is bookmarkable and
 * survives back/forward.
 */
export function AdminFeatureDetailPage() {
    const { feature } = useParams();
    const [searchParams, setSearchParams] = useSearchParams();
    const days: DashboardDays = parseDays(searchParams.get('days'));

    const detail = useQuery({
        queryKey: ['admin', 'dashboard', 'feature', feature, days],
        queryFn: () => fetchDashboardFeatureDetail(feature as UsageFeature, days),
        enabled: feature != null,
    });

    const d = detail.data;
    const title = feature ? featureLabel(feature) : 'Feature';

    return (
        <div className="space-y-8">
            <Link
                to="/admin/dashboard"
                className="inline-block text-xs text-[hsl(var(--admin-quiet))] underline-offset-4 hover:text-foreground hover:underline"
            >
                ← Dashboard
            </Link>
            <PageHead
                title={title}
                lede="Every metered and unmetered LLM call for this feature, aggregated per UTC day."
                actions={
                    <WindowSelect
                        value={days}
                        onChange={(v) => setSearchParams({ days: String(v) })}
                    />
                }
            />

            {detail.isError && (
                <ErrorNote
                    message={
                        feature
                            ? `Couldn't load usage for “${featureLabel(feature)}”.`
                            : "Couldn't load feature usage."
                    }
                    onRetry={() => detail.refetch()}
                />
            )}
            {detail.isPending && <LoadingRows rows={3} />}
            {d && (
                <>
                    <div className="grid grid-cols-2 gap-px border border-[hsl(var(--admin-rule))] bg-[hsl(var(--admin-rule))] md:grid-cols-3 xl:grid-cols-6">
                        <Stat
                            label="Calls"
                            value={num(d.events)}
                            sub={`${num(d.errors)} errored`}
                            tone={d.errors > 0 ? 'danger' : 'default'}
                        />
                        <Stat label="Distinct users" value={num(d.distinct_users)} sub="in window" />
                        <Stat
                            label="Input tokens"
                            value={num(d.input_tokens)}
                            sub={`${num(d.cached_tokens)} from cache`}
                        />
                        <Stat label="Output tokens" value={num(d.output_tokens)} sub="in window" />
                        <Stat label="Avg latency" value={latency(d.avg_latency_ms)} sub="per call" />
                        <Stat
                            label="Errors"
                            value={num(d.errors)}
                            sub={d.errors > 0 ? 'status=error rows' : 'none'}
                            tone={d.errors > 0 ? 'danger' : 'default'}
                        />
                    </div>

                    <div className="grid gap-4 lg:grid-cols-2">
                        <ChartCard
                            title="Calls per day"
                            label={`${title} calls per day`}
                            data={d.series.map((s) => ({ date: s.date, value: s.events }))}
                            errorData={d.series.map((s) => ({ date: s.date, value: s.errors }))}
                            errorLabel="Errors"
                        />
                        <ChartCard
                            title="Tokens per day"
                            label="Tokens (input + output + cached) per day"
                            series={[
                                {
                                    label: 'Input',
                                    color: '--admin-chart-1',
                                    data: d.series.map((s) => ({
                                        date: s.date,
                                        value: s.input_tokens,
                                    })),
                                },
                                {
                                    label: 'Output',
                                    color: '--admin-chart-2',
                                    data: d.series.map((s) => ({
                                        date: s.date,
                                        value: s.output_tokens,
                                    })),
                                },
                                {
                                    label: 'Cached',
                                    color: '--admin-chart-3',
                                    data: d.series.map((s) => ({
                                        date: s.date,
                                        value: s.cached_tokens,
                                    })),
                                },
                            ]}
                        />
                    </div>

                    <Section
                        title="Models"
                        lede="What this feature runs on, split by key mode. App-key usage is spend the deployment pays for; BYOK is the user's own key."
                    >
                        {d.models.length === 0 ? (
                            <Empty>No model usage recorded for this feature yet.</Empty>
                        ) : (
                            <>
                                <TableExport
                                    filename={`feature-models-${feature}-${days}d.csv`}
                                    records={d.models.map((m) => ({
                                        Model: m.model,
                                        Provider: m.provider,
                                        Key: m.key_mode,
                                        Calls: m.requests,
                                        Input: m.input_tokens,
                                        Output: m.output_tokens,
                                        Cached: m.cached_tokens,
                                        'Latency (ms)': m.avg_latency_ms,
                                        Errors: m.errors,
                                    }))}
                                />
                                <Grid>
                                <table className="w-full border-collapse text-sm">
                                    <GridHead>
                                        <tr>
                                            <Th>Model</Th>
                                            <Th className="w-20">Key</Th>
                                            <Th className="w-20">Calls</Th>
                                            <Th className="w-28">Input</Th>
                                            <Th className="w-28">Output</Th>
                                            <Th className="w-28">Cached</Th>
                                            <Th className="w-24">Latency</Th>
                                            <Th className="w-20">Errors</Th>
                                        </tr>
                                    </GridHead>
                                    <tbody>
                                        {d.models.map((m) => (
                                            <Tr key={`${m.provider}/${m.model}/${m.key_mode}`}>
                                                <Td>
                                                    <Mono className="block font-medium text-foreground">
                                                        {m.model}
                                                    </Mono>
                                                    <Mono className="mt-0.5 block text-[0.6875rem] text-[hsl(var(--admin-quiet))]">
                                                        {m.provider}
                                                    </Mono>
                                                </Td>
                                                <Td>
                                                    {m.key_mode === 'app' ? (
                                                        <Chip tone="signal">app key</Chip>
                                                    ) : (
                                                        <Chip tone="muted">BYOK</Chip>
                                                    )}
                                                </Td>
                                                <Td>
                                                    <Mono>{num(m.requests)}</Mono>
                                                </Td>
                                                <Td>
                                                    <Mono>{num(m.input_tokens)}</Mono>
                                                </Td>
                                                <Td>
                                                    <Mono>{num(m.output_tokens)}</Mono>
                                                </Td>
                                                <Td>
                                                    <Mono>{num(m.cached_tokens)}</Mono>
                                                </Td>
                                                <Td>
                                                    <Mono>{latency(m.avg_latency_ms)}</Mono>
                                                </Td>
                                                <Td>
                                                    {m.errors > 0 ? (
                                                        <Chip tone="danger">{m.errors}</Chip>
                                                    ) : (
                                                        <Mono className="text-[hsl(var(--admin-quiet))]">
                                                            0
                                                        </Mono>
                                                    )}
                                                </Td>
                                                    </Tr>
                                                ))}
                                            </tbody>
                                        </table>
                                    </Grid>
                                </>
                            )}
                        </Section>

                    <Section
                        title="Top consumers"
                        lede="Users who spent the most tokens (input + output) on this feature in the window."
                    >
                        {d.users.length === 0 ? (
                            <Empty>No consumption recorded for this feature yet.</Empty>
                        ) : (
                            <>
                                <TableExport
                                    filename={`feature-users-${feature}-${days}d.csv`}
                                    records={d.users.map((u) => ({
                                        User: u.display_name ?? u.email ?? 'System / background',
                                        Email: u.email,
                                        Calls: u.events,
                                        Input: u.input_tokens,
                                        Output: u.output_tokens,
                                        'Total tokens': u.total_tokens,
                                    }))}
                                />
                                <Grid>
                                <table className="w-full border-collapse text-sm">
                                    <GridHead>
                                        <tr>
                                            <Th>User</Th>
                                            <Th className="w-24">Calls</Th>
                                            <Th className="w-28">Input</Th>
                                            <Th className="w-28">Output</Th>
                                            <Th className="w-28">Total tokens</Th>
                                        </tr>
                                    </GridHead>
                                    <tbody>
                                        {d.users.map((u) => (
                                            <Tr key={u.user_id ?? 'system'}>
                                                <Td>
                                                    <span className="block font-medium text-foreground">
                                                        {u.display_name ??
                                                            u.email ??
                                                            'System / background'}
                                                    </span>
                                                    {u.display_name && u.email && (
                                                        <Mono className="mt-0.5 block text-[hsl(var(--admin-quiet))]">
                                                            {u.email}
                                                        </Mono>
                                                    )}
                                                </Td>
                                                <Td>
                                                    <Mono>{num(u.events)}</Mono>
                                                </Td>
                                                <Td>
                                                    <Mono>{num(u.input_tokens)}</Mono>
                                                </Td>
                                                <Td>
                                                    <Mono>{num(u.output_tokens)}</Mono>
                                                </Td>
                                                <Td>
                                                    <Mono className="font-medium">
                                                        {num(u.total_tokens)}
                                                    </Mono>
                                                </Td>
                                            </Tr>
                                        ))}
                                    </tbody>
                                </table>
                                </Grid>
                            </>
                        )}
                    </Section>
                </>
            )}
        </div>
    );
}
