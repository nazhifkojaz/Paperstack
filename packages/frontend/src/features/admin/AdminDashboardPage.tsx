import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
    fetchDashboardModels,
    fetchDashboardOverview,
    fetchDashboardTopUsers,
    fetchDashboardUsage,
    modelDetailPath,
    userDetailPath,
    type DashboardDays,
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

export function AdminDashboardPage() {
    const navigate = useNavigate();
    const [days, setDays] = useState<DashboardDays>(7);

    const overview = useQuery({
        queryKey: ['admin', 'dashboard', 'overview'],
        queryFn: fetchDashboardOverview,
    });
    const usage = useQuery({
        queryKey: ['admin', 'dashboard', 'usage', days],
        queryFn: () => fetchDashboardUsage(days),
    });
    const models = useQuery({
        queryKey: ['admin', 'dashboard', 'models', days],
        queryFn: () => fetchDashboardModels(days),
    });
    const topUsers = useQuery({
        queryKey: ['admin', 'dashboard', 'top-users', days],
        queryFn: () => fetchDashboardTopUsers(days),
    });

    const o = overview.data;

    return (
        <div className="space-y-8">
            <PageHead
                title="Dashboard"
                lede="What the app is doing: who is using it, which models carry the load, and what it costs in tokens. Telemetry starts at deploy — there is no history before that."
                actions={<WindowSelect value={days} onChange={setDays} />}
            />

            {overview.isError && (
                <ErrorNote
                    message="Couldn't load the overview."
                    onRetry={() => overview.refetch()}
                />
            )}
            {overview.isPending && <LoadingRows rows={2} />}
            {o && (
                <div className="grid grid-cols-2 gap-px border border-[hsl(var(--admin-rule))] bg-[hsl(var(--admin-rule))] md:grid-cols-3 xl:grid-cols-6">
                    <Stat label="Users" value={num(o.total_users)} sub={`+${num(o.signups_7d)} this week`} />
                    <Stat
                        label="Active today"
                        value={num(o.active_users_today)}
                        sub="users with ≥1 LLM call"
                    />
                    <Stat
                        label="LLM calls today"
                        value={num(o.events_today)}
                        sub={`${num(o.errors_today)} errored`}
                        tone={o.errors_today > 0 ? 'danger' : 'default'}
                    />
                    <Stat
                        label="Input tokens"
                        value={num(o.tokens_in_today)}
                        sub={`${num(o.tokens_cached_today)} from cache`}
                    />
                    <Stat label="Output tokens" value={num(o.tokens_out_today)} sub="today" />
                    <Stat label="New accounts" value={num(o.signups_30d)} sub="last 30 days" />
                </div>
            )}

            <Section
                title="Usage"
                lede="Every metered and unmetered LLM call, aggregated per UTC day."
            >
                {usage.isError && (
                    <ErrorNote message="Couldn't load usage." onRetry={() => usage.refetch()} />
                )}
                {usage.isPending && <LoadingRows rows={3} />}
                {usage.data && (
                    <>
                        <div className="grid gap-4 lg:grid-cols-2">
                            <ChartCard
                                title="LLM calls per day"
                                label="LLM calls per day"
                                data={usage.data.series.map((d) => ({
                                    date: d.date,
                                    value: d.events,
                                }))}
                                errorData={usage.data.series.map((d) => ({
                                    date: d.date,
                                    value: d.errors,
                                }))}
                                errorLabel="Errors"
                            />
                            <ChartCard
                                title="Tokens per day"
                                label="Tokens (input + output + cached) per day"
                                series={[
                                    {
                                        label: 'Input',
                                        color: '--admin-chart-1',
                                        data: usage.data.series.map((d) => ({
                                            date: d.date,
                                            value: d.input_tokens,
                                        })),
                                    },
                                    {
                                        label: 'Output',
                                        color: '--admin-chart-2',
                                        data: usage.data.series.map((d) => ({
                                            date: d.date,
                                            value: d.output_tokens,
                                        })),
                                    },
                                    {
                                        label: 'Cached',
                                        color: '--admin-chart-3',
                                        data: usage.data.series.map((d) => ({
                                            date: d.date,
                                            value: d.cached_tokens,
                                        })),
                                    },
                                ]}
                            />
                        </div>

                        {usage.data.features.length === 0 ? (
                            <Empty>No LLM calls recorded in this window yet.</Empty>
                        ) : (
                            <>
                                <TableExport
                                    filename={`features-${days}d.csv`}
                                    records={usage.data.features.map((f) => ({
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
                                            {usage.data.features.map((f) => (
                                                <Tr
                                                    key={f.feature}
                                                    onClick={() =>
                                                        navigate(
                                                            `/admin/dashboard/feature/${encodeURIComponent(f.feature)}`,
                                                        )
                                                    }
                                                >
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
                    </>
                )}
            </Section>

            <Section
                title="Models"
                lede="Per-model load over the window. App-key usage is spend the deployment pays for; BYOK is the user's own key."
            >
                {models.isError && (
                    <ErrorNote message="Couldn't load models." onRetry={() => models.refetch()} />
                )}
                {models.isPending && <LoadingRows rows={4} />}
                {models.data && models.data.models.length === 0 && (
                    <Empty>No model usage recorded in this window yet.</Empty>
                )}
                {models.data && models.data.models.length > 0 && (
                    <>
                        <TableExport
                            filename={`models-${days}d.csv`}
                            records={models.data.models.map((m) => ({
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
                                {models.data.models.map((m) => (
                                    <Tr
                                        key={`${m.provider}/${m.model}/${m.key_mode}`}
                                        onClick={() =>
                                            navigate(modelDetailPath(m.provider, m.model))
                                        }
                                    >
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
                title="People"
                lede="Signups and activity predate telemetry, so these series reach back the full window from day one."
            >
                {usage.data && (
                    <div className="grid gap-4 lg:grid-cols-3">
                        <ChartCard
                            title="Signups per day"
                            label="New accounts per day"
                            data={usage.data.growth.map((d) => ({ date: d.date, value: d.signups }))}
                        />
                        <ChartCard
                            title="PDFs uploaded per day"
                            label="PDFs uploaded per day"
                            data={usage.data.activity.map((d) => ({ date: d.date, value: d.pdfs }))}
                        />
                        <ChartCard
                            title="Chat messages per day"
                            label="Chat messages per day"
                            data={usage.data.activity.map((d) => ({
                                date: d.date,
                                value: d.chat_messages,
                            }))}
                        />
                    </div>
                )}

                {topUsers.isError && (
                    <ErrorNote
                        message="Couldn't load top users."
                        onRetry={() => topUsers.refetch()}
                    />
                )}
                {topUsers.isPending && <LoadingRows rows={3} />}
                {topUsers.data && topUsers.data.users.length === 0 && (
                    <Empty>No consumption recorded in this window yet.</Empty>
                )}
                {topUsers.data && topUsers.data.users.length > 0 && (
                    <>
                        <TableExport
                            filename={`top-users-${days}d.csv`}
                            records={topUsers.data.users.map((u) => ({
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
                                {topUsers.data.users.map((u) => (
                                    <Tr
                                        key={u.user_id ?? 'system'}
                                        onClick={() => navigate(userDetailPath(u.user_id))}
                                    >
                                        <Td>
                                            <span className="block font-medium text-foreground">
                                                {u.display_name ?? u.email ?? 'System / background'}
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
                                            <Mono className="font-medium">{num(u.total_tokens)}</Mono>
                                        </Td>
                                    </Tr>
                                ))}
                            </tbody>
                        </table>
                        </Grid>
                    </>
                )}
            </Section>
        </div>
    );
}
