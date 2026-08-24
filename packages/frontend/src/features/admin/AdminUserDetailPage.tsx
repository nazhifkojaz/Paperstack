import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { fetchDashboardUserDetail, parseDays, type DashboardDays } from '@/api/admin';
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
import { num } from './format';

/**
 * Drill-down for one user's consumption — or, via the `system` sentinel,
 * for background jobs with no acting user. The window lives in the URL
 * (`?days=30`). A 404 means the user row itself doesn't exist; a real
 * user with no events renders a valid empty state.
 */
export function AdminUserDetailPage() {
    const { userId } = useParams();
    const [searchParams, setSearchParams] = useSearchParams();
    const days: DashboardDays = parseDays(searchParams.get('days'));

    const detail = useQuery({
        queryKey: ['admin', 'dashboard', 'user', userId, days],
        queryFn: () => fetchDashboardUserDetail(userId as string, days),
        enabled: userId != null,
    });

    const d = detail.data;
    const isSystem = d?.is_system ?? userId === 'system';
    const title = isSystem
        ? 'System / background'
        : (d?.display_name ?? d?.email ?? 'User');
    // The identity line under the title: email when it isn't the title,
    // a note for the sentinel.
    const count = isSystem
        ? 'usage_events rows with no acting user'
        : d?.email && d.email !== title
          ? d.email
          : undefined;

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
                lede={
                    isSystem
                        ? 'LLM calls made by the system (background jobs with no acting user), aggregated per UTC day.'
                        : 'This user\u2019s LLM consumption, aggregated per UTC day.'
                }
                count={count}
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
                        userId
                            ? `Couldn't load usage for this user — the account doesn't exist.`
                            : "Couldn't load user usage."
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
                            value={num(d.calls)}
                            sub={`${num(d.errors)} errored`}
                            tone={d.errors > 0 ? 'danger' : 'default'}
                        />
                        <Stat
                            label="Errors"
                            value={num(d.errors)}
                            sub={d.errors > 0 ? 'status=error rows' : 'none'}
                            tone={d.errors > 0 ? 'danger' : 'default'}
                        />
                        <Stat
                            label="Input tokens"
                            value={num(d.input_tokens)}
                            sub={`${num(d.cached_tokens)} from cache`}
                        />
                        <Stat label="Output tokens" value={num(d.output_tokens)} sub="in window" />
                        <Stat
                            label="Active days"
                            value={num(d.active_days)}
                            sub={`of ${d.days} in window`}
                        />
                        <Stat
                            label="Features used"
                            value={num(d.features_used)}
                            sub="distinct features"
                        />
                    </div>

                    <div className="grid gap-4 lg:grid-cols-2">
                        <ChartCard
                            title="Calls per day"
                            label="Calls per day"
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
                        title="Features"
                        lede="What this account uses across the window."
                    >
                        {d.features.length === 0 ? (
                            <Empty>No usage recorded for this account in this window.</Empty>
                        ) : (
                            <>
                                <TableExport
                                    filename={`user-features-${userId}-${days}d.csv`}
                                    records={d.features.map((f) => ({
                                        Feature: featureLabel(f.feature),
                                        Calls: f.events,
                                        Input: f.input_tokens,
                                        Output: f.output_tokens,
                                        Cached: f.cached_tokens,
                                    }))}
                                />
                                <Grid>
                                <table className="w-full border-collapse text-sm">
                                    <GridHead>
                                        <tr>
                                            <Th>Feature</Th>
                                            <Th className="w-24">Calls</Th>
                                            <Th className="w-28">Input</Th>
                                            <Th className="w-28">Output</Th>
                                            <Th className="w-28">Cached</Th>
                                        </tr>
                                    </GridHead>
                                    <tbody>
                                        {d.features.map((f) => (
                                            <Tr key={f.feature}>
                                                <Td className="font-medium text-foreground">
                                                    {featureLabel(f.feature)}
                                                </Td>
                                                <Td>
                                                    <Mono>{num(f.events)}</Mono>
                                                </Td>
                                                <Td>
                                                    <Mono>{num(f.input_tokens)}</Mono>
                                                </Td>
                                                <Td>
                                                    <Mono>{num(f.output_tokens)}</Mono>
                                                </Td>
                                                <Td>
                                                    <Mono>{num(f.cached_tokens)}</Mono>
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
                        title="Models"
                        lede="What this account runs on, split by key mode. App-key usage is spend the deployment pays for; BYOK is the user's own key."
                    >
                        {d.models.length === 0 ? (
                            <Empty>No model usage recorded for this account in this window.</Empty>
                        ) : (
                            <>
                                <TableExport
                                    filename={`user-models-${userId}-${days}d.csv`}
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
