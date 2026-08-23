import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { fetchAdminSettings, updateAdminSettings, type AdminSetting } from '@/api/admin';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from '@/components/ui/select';
import { Chip, ErrorNote, LoadingRows, Mono, PageHead } from './components/AdminPrimitives';
import { cn } from '@/lib/utils';

/**
 * Where a value sits between its bounds, and how far it has been moved from
 * the code default.
 *
 * The API hands over `minimum`, `maximum`, `default`, `value`, and
 * `is_overridden` for every knob, which is enough to draw the whole picture
 * rather than just print a number in a box. The track answers the question the
 * number alone can't: is this near the edge of its range, and how far is it
 * from what the code intended?
 */
function DriftTrack({ setting, current }: { setting: AdminSetting; current: number }) {
    const { minimum, maximum } = setting;
    if (minimum == null || maximum == null || maximum <= minimum) return null;

    const pct = (v: number) => ((v - minimum) / (maximum - minimum)) * 100;
    const defaultValue = Number(setting.default);
    const currentPct = Math.min(100, Math.max(0, pct(current)));
    const defaultPct = Math.min(100, Math.max(0, pct(defaultValue)));
    const moved = Math.abs(current - defaultValue) > Number.EPSILON;

    const left = Math.min(currentPct, defaultPct);
    const width = Math.abs(currentPct - defaultPct);

    return (
        <div className="mt-3">
            <div className="relative h-1.5 w-full rounded-full bg-[hsl(var(--admin-rule))]/60">
                {/* The span between default and current — the drift itself. */}
                {moved && (
                    <span
                        className="absolute top-0 h-full rounded-full bg-[hsl(var(--admin-signal))]/35"
                        style={{ left: `${left}%`, width: `${width}%` }}
                    />
                )}
                {/* Where the code says it should be. */}
                <span
                    className="absolute top-1/2 h-3 w-px -translate-y-1/2 bg-[hsl(var(--admin-quiet))]"
                    style={{ left: `${defaultPct}%` }}
                    aria-hidden="true"
                />
                {/* Where it actually is. */}
                <span
                    className={cn(
                        'absolute top-1/2 h-3 w-1 -translate-x-1/2 -translate-y-1/2 rounded-sm',
                        moved ? 'bg-[hsl(var(--admin-signal))]' : 'bg-foreground',
                    )}
                    style={{ left: `${currentPct}%` }}
                    aria-hidden="true"
                />
            </div>
            {/* The default label sits under its own tick rather than centred.
                Centring it implies a position it doesn't have — a default of
                0.7 on a 0–1 track would read as sitting at the midpoint. It is
                clamped away from the ends so it can't collide with min/max. */}
            {/* Plain spans, not <Mono>: this row needs an inline `left`, which
                the shared component doesn't forward. */}
            <div className="relative mt-1.5 h-4 text-[0.6875rem] text-[hsl(var(--admin-quiet))]">
                <span className="admin-mono absolute left-0">{minimum}</span>
                <span
                    className="admin-mono absolute -translate-x-1/2 whitespace-nowrap"
                    style={{ left: `${Math.min(78, Math.max(22, defaultPct))}%` }}
                >
                    default {String(setting.default)}
                </span>
                <span className="admin-mono absolute right-0">{maximum}</span>
            </div>
        </div>
    );
}

export function AdminSettingsPage() {
    const queryClient = useQueryClient();
    const { data, isPending, isError, refetch } = useQuery({
        queryKey: ['admin', 'settings'],
        queryFn: fetchAdminSettings,
    });

    /**
     * Sparse overlay of edited values only. Untouched knobs keep reading from
     * the server, so an override applied elsewhere is never hidden behind a
     * stale local copy of the whole table.
     */
    const [edits, setEdits] = useState<Record<string, unknown>>({});

    const save = useMutation({
        mutationFn: updateAdminSettings,
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['admin'] });
            setEdits({});
            toast.success('Settings saved');
        },
        onError: (err: Error) => toast.error(err.message),
    });

    const settings = data ?? [];
    const valueFor = (s: AdminSetting) => (s.key in edits ? edits[s.key] : s.value);
    const changed = settings.filter((s) => s.key in edits && edits[s.key] !== s.value).map((s) => s.key);
    const overridden = settings.filter((s) => s.is_overridden);

    return (
        <div className="space-y-6">
            <PageHead
                title="Settings"
                lede="Tuning values that normally live in code. An override applies on the next request and survives restarts until you clear it."
                count={
                    settings.length
                        ? `${settings.length} editable · ${overridden.length} overridden`
                        : undefined
                }
                actions={
                    <Button
                        size="sm"
                        disabled={changed.length === 0 || save.isPending}
                        onClick={() =>
                            save.mutate(Object.fromEntries(changed.map((k) => [k, edits[k]])))
                        }
                    >
                        {save.isPending
                            ? 'Saving…'
                            : changed.length
                              ? `Save ${changed.length} change${changed.length === 1 ? '' : 's'}`
                              : 'Save changes'}
                    </Button>
                }
            />

            {isError && <ErrorNote message="Couldn't load settings." onRetry={refetch} />}
            {isPending && <LoadingRows rows={8} />}

            {!isPending && !isError && (
                <>
                    <p className="max-w-2xl text-xs leading-relaxed text-[hsl(var(--admin-quiet))]">
                        Only these values are editable. Credentials and connection strings aren’t
                        listed here and can’t be read or written through this page.
                    </p>

                    <div className="grid gap-px border border-[hsl(var(--admin-rule))] bg-[hsl(var(--admin-rule))] sm:grid-cols-2 xl:grid-cols-3">
                        {settings.map((setting) => (
                            <SettingCell
                                key={setting.key}
                                setting={setting}
                                value={valueFor(setting)}
                                dirty={changed.includes(setting.key)}
                                onChange={(v) => setEdits((e) => ({ ...e, [setting.key]: v }))}
                                onReset={() => save.mutate({ [setting.key]: null })}
                            />
                        ))}
                    </div>
                </>
            )}
        </div>
    );
}

function SettingCell({
    setting,
    value,
    dirty,
    onChange,
    onReset,
}: {
    setting: AdminSetting;
    value: unknown;
    dirty: boolean;
    onChange: (value: unknown) => void;
    onReset: () => void;
}) {
    const numeric = setting.type === 'int' || setting.type === 'float';

    // An overridden cell gets an edge marker, not a background wash: tinting
    // the whole cell reads as "inactive", the opposite of what it means.
    return (
        <div
            className={cn(
                'flex flex-col border-l-2 border-l-transparent bg-background p-4',
                setting.is_overridden && 'border-l-[hsl(var(--admin-signal))]',
            )}
        >
            <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                    <label
                        htmlFor={setting.key}
                        className="block text-sm font-medium text-foreground"
                    >
                        {setting.label}
                    </label>
                    <Mono className="mt-0.5 block truncate text-[0.6875rem] text-[hsl(var(--admin-quiet))]">
                        {setting.key}
                    </Mono>
                </div>
                {setting.is_overridden && <Chip tone="signal">Overridden</Chip>}
            </div>

            <p className="mt-2 flex-1 text-xs leading-relaxed text-[hsl(var(--admin-quiet))]">
                {setting.description}
            </p>

            <div className="mt-3 flex items-center gap-2">
                {setting.type === 'bool' && (
                    <Switch
                        id={setting.key}
                        checked={Boolean(value)}
                        onCheckedChange={onChange}
                        aria-label={setting.label}
                    />
                )}

                {setting.type === 'str' && setting.choices && (
                    <Select value={String(value ?? '')} onValueChange={onChange}>
                        <SelectTrigger id={setting.key} className="h-8 w-full text-xs">
                            <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                            {setting.choices.map((choice) => (
                                <SelectItem key={choice} value={choice}>
                                    {choice}
                                </SelectItem>
                            ))}
                        </SelectContent>
                    </Select>
                )}

                {numeric && (
                    <Input
                        id={setting.key}
                        type="number"
                        inputMode="decimal"
                        step={setting.type === 'float' ? 0.05 : 1}
                        min={setting.minimum ?? undefined}
                        max={setting.maximum ?? undefined}
                        value={String(value ?? '')}
                        onChange={(e) =>
                            onChange(
                                setting.type === 'float'
                                    ? Number(e.target.value)
                                    : Math.trunc(Number(e.target.value)),
                            )
                        }
                        className={cn(
                            'admin-mono h-8 w-24 text-sm',
                            dirty &&
                                'border-[hsl(var(--admin-signal))] ring-1 ring-[hsl(var(--admin-signal))]/30',
                        )}
                    />
                )}

                {setting.is_overridden && (
                    <button
                        type="button"
                        onClick={onReset}
                        className="ml-auto text-xs text-[hsl(var(--admin-quiet))] underline underline-offset-4 hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
                    >
                        Reset to default
                    </button>
                )}
            </div>

            {numeric && <DriftTrack setting={setting} current={Number(value ?? 0)} />}
        </div>
    );
}
