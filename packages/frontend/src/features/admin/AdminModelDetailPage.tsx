import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { fetchDashboardModelDetail, parseDays, type DashboardDays } from '@/api/admin';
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

/** Share/rate as a percentage; null ("not reported") is an em dash, never 0%. */
function pct(share: number | null): string {
    return share == null ? '—' : `${Math.round(share * 1000) / 10}%`;
}

/**
 * Drill-down for one (provider, model): daily load, tokens, latency and
 * error rate, plus what the model serves and who bears its cost. Model
 * ids contain slashes, so the router matches a splat and `model` here is
 * the joined splat value. The window lives in the URL (`?days=30`).
 */
export function AdminModelDetailPage() {
    const { provider, '*': splat } = useParams();
    const model = splat ?? '';
    const [searchParams, setSearchParams] = useSearchParams();
    const days: DashboardDays = parseDays(searchParams.get('days'));

    const detail = useQuery({
        queryKey: ['admin', 'dashboard', 'model', provider, model, days],
        queryFn: () => fetchDashboardModelDetail(provider as string, model, days),
        enabled: provider != null && model !== '',
    });

    const d = detail.data;

    return (
        <div className="space-y-8">
            <Link
                to="/admin/dashboard"
                className="inline-block text-xs text-[hsl(var(--admin-quiet))] underline-offset-4 hover:text-foreground hover:underline"
            >
                ← Dashboard
            </Link>
            <PageHead
                title={model || 'Model'}
                lede={`Daily load, tokens, latency and error rate for this model on ${provider ?? '—'}, aggregated per UTC day.`}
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
                        model
                            ? `Couldn't load usage for “${model}” — no recorded events in this window.`
                            : "Couldn't load model usage."
                    }
                    onRetry={() => detail.refetch()}
                />
            )}
            {detail.isPending && <LoadingRows rows={3} />}
            {d && (
                <>
                    <div className="grid grid-cols-2 gap-px border border-[hsl(var(--admin-rule))] bg-[hsl(var(--admin-rule))] md:grid-cols-3 xl:grid-cols-6">
                        <Stat
                            label="Requests"
                            value={num(d.requests)}
                            sub={`${pct(d.error_rate)} error rate`}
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
                            sub={`${pct(d.cache_share)} from cache`}
                        />
                        <Stat label="Output tokens" value={num(d.output_tokens)} sub="in window" />
                        <Stat label="Cached tokens" value={num(d.cached_tokens)} sub="in window" />
                        <Stat label="Avg latency" value={latency(d.avg_latency_ms)} sub="per request" />
                    </div>

                    <div className="grid gap-4 lg:grid-cols-2">
                        <ChartCard
                            title="Requests per day"
                            label="Requests per day"
                            data={d.series.map((s) => ({ date: s.date, value: s.requests }))}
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
                        <ChartCard
                            title="Latency per day"
                            label="Average latency per day, in milliseconds"
                            data={d.series.map((s) => ({
                                date: s.date,
                                value: s.avg_latency_ms,
                            }))}
                            color="--admin-chart-4"
                        />
                    </div>

                    <Section
                        title="Features"
                        lede="What this model is used for across the window."
                    >
                        {d.features.length === 0 ? (
                            <Empty>No feature usage recorded for this model yet.</Empty>
                        ) : (
                            <>
                                <TableExport
                                    filename={`model-features-${provider}-${days}d.csv`}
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
                        title="Key modes"
                        lede="Who bears the cost. App-key usage is spend the deployment pays for; BYOK is the user's own key."
                    >
                        {d.key_modes.length === 0 ? (
                            <Empty>No key-mode usage recorded for this model yet.</Empty>
                        ) : (
                            <>
                                <TableExport
                                    filename={`model-key-modes-${provider}-${days}d.csv`}
                                    records={d.key_modes.map((k) => ({
                                        Key: k.key_mode,
                                        Requests: k.requests,
                                        Input: k.input_tokens,
                                        Output: k.output_tokens,
                                        Cached: k.cached_tokens,
                                    }))}
                                />
                                <Grid>
                                <table className="w-full border-collapse text-sm">
                                    <GridHead>
                                        <tr>
                                            <Th className="w-28">Key</Th>
                                            <Th className="w-24">Requests</Th>
                                            <Th className="w-28">Input</Th>
                                            <Th className="w-28">Output</Th>
                                            <Th className="w-28">Cached</Th>
                                        </tr>
                                    </GridHead>
                                    <tbody>
                                        {d.key_modes.map((k) => (
                                            <Tr key={k.key_mode}>
                                                <Td>
                                                    {k.key_mode === 'app' ? (
                                                        <Chip tone="signal">app key</Chip>
                                                    ) : (
                                                        <Chip tone="muted">BYOK</Chip>
                                                    )}
                                                </Td>
                                                <Td>
                                                    <Mono>{num(k.requests)}</Mono>
                                                </Td>
                                                <Td>
                                                    <Mono>{num(k.input_tokens)}</Mono>
                                                </Td>
                                                <Td>
                                                    <Mono>{num(k.output_tokens)}</Mono>
                                                </Td>
                                                <Td>
                                                    <Mono>{num(k.cached_tokens)}</Mono>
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
