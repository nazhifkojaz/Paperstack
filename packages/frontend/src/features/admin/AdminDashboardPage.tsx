import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
    fetchDashboardModels,
    fetchDashboardOverview,
    fetchDashboardTopUsers,
    fetchDashboardUsage,
    type DashboardDays,
    type UsageFeature,
} from '@/api/admin';
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from '@/components/ui/select';
import {
    Chip,
    Empty,
    ErrorNote,
    Eyebrow,
    Grid,
    GridHead,
    LoadingRows,
    Mono,
    PageHead,
    Td,
    Th,
    Tr,
} from './components/AdminPrimitives';
import { MiniBars, type BarDatum } from './components/MiniBars';
import { cn } from '@/lib/utils';

const FEATURE_LABELS: Record<UsageFeature, string> = {
    chat: 'Chat',
    explain_paraphrase: 'Explain & paraphrase',
    auto_highlight_quick: 'Auto-highlight · quick',
    auto_highlight_thorough: 'Auto-highlight · thorough',
    summary: 'Summaries',
    collection_insight: 'Collection insights',
    paper_queries: 'Paper queries',
};

const compact = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 });

/** null means "the provider reported nothing" — it is never rendered as 0. */
function num(value: number | null | undefined): string {
    return value == null ? '—' : compact.format(value);
}

function latency(ms: number | null): string {
    if (ms == null) return '—';
    return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`;
}

function Stat({
    label,
    value,
    sub,
    tone = 'default',
}: {
    label: string;
    value: string;
    sub?: string;
    tone?: 'default' | 'danger';
}) {
    return (
        <div className="bg-background px-4 py-3.5">
            <Eyebrow>{label}</Eyebrow>
            <Mono
                className={cn(
                    'mt-2 block text-xl font-semibold tracking-tight',
                    tone === 'danger' ? 'text-destructive' : 'text-foreground',
                )}
            >
                {value}
            </Mono>
            {sub && (
                <span className="mt-1 block text-xs text-[hsl(var(--admin-quiet))]">{sub}</span>
            )}
        </div>
    );
}

function Section({
    title,
    lede,
    children,
}: {
    title: string;
    lede: string;
    children: React.ReactNode;
}) {
    return (
        <section className="space-y-3">
            <div>
                <h2 className="text-sm font-semibold text-foreground">{title}</h2>
                <p className="mt-0.5 text-xs text-[hsl(var(--admin-quiet))]">{lede}</p>
            </div>
            {children}
        </section>
    );
}

function ChartCard({ title, data, label }: { title: string; data: BarDatum[]; label: string }) {
    return (
        <div className="border border-[hsl(var(--admin-rule))] bg-background px-4 py-3.5">
            <Eyebrow>{title}</Eyebrow>
            <div className="mt-3">
                <MiniBars data={data} label={label} formatValue={(v) => num(v)} />
            </div>
        </div>
    );
}

export function AdminDashboardPage() {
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
                actions={
                    <Select
                        value={String(days)}
                        onValueChange={(v) => setDays(Number(v) === 30 ? 30 : 7)}
                    >
                        <SelectTrigger className="h-8 w-32 text-xs" aria-label="Dashboard window">
                            <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                            <SelectItem value="7">Last 7 days</SelectItem>
                            <SelectItem value="30">Last 30 days</SelectItem>
                        </SelectContent>
                    </Select>
                }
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
                            />
                            <ChartCard
                                title="Tokens per day"
                                label="Tokens (input + output) per day"
                                data={usage.data.series.map((d) => ({
                                    date: d.date,
                                    // Both null means nothing was reported —
                                    // a gap is honest, a zero bar is not.
                                    value:
                                        d.input_tokens == null && d.output_tokens == null
                                            ? null
                                            : (d.input_tokens ?? 0) + (d.output_tokens ?? 0),
                                }))}
                            />
                        </div>

                        {usage.data.features.length === 0 ? (
                            <Empty>No LLM calls recorded in this window yet.</Empty>
                        ) : (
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
                                            <Tr key={f.feature}>
                                                <Td className="font-medium text-foreground">
                                                    {FEATURE_LABELS[f.feature] ?? f.feature}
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
                                    <Tr key={u.user_id ?? 'system'}>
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
                )}
            </Section>
        </div>
    );
}
