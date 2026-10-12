import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronDown, ChevronUp, Plus, Star } from 'lucide-react';
import { toast } from 'sonner';
import {
    deleteAdminModel,
    fetchAdminModels,
    reorderAdminModels,
    updateAdminModel,
    type AdminModel,
    type AdminModelUpdate,
    type ModelProvider,
} from '@/api/admin';
import { Button } from '@/components/ui/button';
import { Switch } from '@/components/ui/switch';
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from '@/components/ui/dialog';
import {
    Chip,
    Empty,
    ErrorNote,
    Grid,
    GridHead,
    LoadingRows,
    Mono,
    PageHead,
    Td,
    Th,
    Tr,
} from './components/AdminPrimitives';
import { ModelEditor, type EditorTarget } from './components/ModelEditor';
import {
    FORMAT_DETAIL,
    FORMAT_NAME,
    PROVIDER_NAME,
    formatOf,
    listing,
    toGroup,
    useUpstreamModels,
    type PickerGroup,
    type WireFormat,
} from './upstreamModels';

function useModelMutation(onDone: () => void) {
    const queryClient = useQueryClient();
    return (label: string) => ({
        onSuccess: () => {
            // Every admin write refreshes the server cache too, so the posture
            // strip and rail counts have to re-read alongside the table.
            queryClient.invalidateQueries({ queryKey: ['admin'] });
            toast.success(label);
            onDone();
        },
        onError: (err: Error) => toast.error(err.message),
    });
}

/** Only says something when the provider's own list gives reason to look. */
function ListingFlag({ state, provider }: { state: ReturnType<typeof listing>; provider: string }) {
    if (state === 'unlisted') {
        return (
            <span title={`${provider}’s model list doesn’t include this id.`}>
                <Chip tone="signal">Not listed</Chip>
            </span>
        );
    }
    if (state === 'retiring') {
        return (
            <span title={`${provider} has announced this model’s retirement.`}>
                <Chip tone="signal">Retiring</Chip>
            </span>
        );
    }
    if (state === 'unsupported') {
        return (
            <span
                title={`${provider} refused this model in every format Paperstack speaks, so it can’t answer here.`}
            >
                <Chip tone="signal">Refused</Chip>
            </span>
        );
    }
    return null;
}

/** How Paperstack talks to a model OpenCode doesn't serve over chat. Not a warning. */
function FormatTag({ format }: { format: WireFormat | null }) {
    if (!format) return null;
    return (
        <span title={`OpenCode serves this model over ${FORMAT_DETAIL[format]}, not chat.`}>
            <Chip tone="muted">{FORMAT_NAME[format]}</Chip>
        </span>
    );
}

/**
 * The serving chain, read top to bottom the way a request travels it: the
 * provider and model that answer, then the OpenCode model that takes over.
 */
function ServingChain({
    model,
    groups,
    globalFallback,
}: {
    model: AdminModel;
    groups: Record<'opencode' | 'anthropic', PickerGroup>;
    globalFallback: string | null;
}) {
    const servedId = model.upstream_model ?? model.model_id;
    const fallbackId = model.fallback_model ?? globalFallback;
    const provider = model.provider === 'anthropic' ? 'anthropic' : 'opencode';

    return (
        <dl className="grid min-w-60 grid-cols-[4.5rem_minmax(0,1fr)] items-baseline gap-x-3 gap-y-1">
            <dt className="text-xs font-medium text-foreground">{PROVIDER_NAME[provider]}</dt>
            <dd className="flex min-w-0 items-center gap-1.5">
                <Mono className="truncate text-foreground">{servedId}</Mono>
                <FormatTag format={formatOf(groups[provider], servedId)} />
                <ListingFlag
                    state={listing(groups[provider], servedId)}
                    provider={PROVIDER_NAME[provider]}
                />
            </dd>
            <dt className="text-xs text-[hsl(var(--admin-quiet))]">Fallback</dt>
            <dd className="flex min-w-0 items-center gap-1.5">
                {fallbackId ? (
                    <Mono className="truncate text-[hsl(var(--admin-quiet))]">{fallbackId}</Mono>
                ) : (
                    <span className="text-xs text-[hsl(var(--admin-quiet))]">Global fallback</span>
                )}
                {model.fallback_model === null && fallbackId && (
                    <span className="text-xs text-[hsl(var(--admin-quiet))]">global</span>
                )}
                {fallbackId && <FormatTag format={formatOf(groups.opencode, fallbackId)} />}
                {fallbackId && (
                    <ListingFlag state={listing(groups.opencode, fallbackId)} provider="OpenCode" />
                )}
            </dd>
        </dl>
    );
}

export function AdminModelsPage() {
    const [pendingDelete, setPendingDelete] = useState<AdminModel | null>(null);
    const [editor, setEditor] = useState<{
        open: boolean;
        target: EditorTarget | null;
        session: number;
    }>({ open: false, target: null, session: 0 });
    const handlers = useModelMutation(() => setPendingDelete(null));

    const { data, isPending, isError, refetch } = useQuery({
        queryKey: ['admin', 'models'],
        queryFn: fetchAdminModels,
    });
    const opencode = useUpstreamModels('opencode');
    const claude = useUpstreamModels('anthropic');
    const upstream = {
        opencode: toGroup('opencode', opencode),
        anthropic: toGroup('anthropic', claude),
    };
    const globalFallback = opencode.data?.global_fallback ?? null;

    const update = useMutation({
        mutationFn: ({ id, ...patch }: { id: string } & AdminModelUpdate) =>
            updateAdminModel(id, patch),
        ...handlers('Model updated'),
    });
    const reorder = useMutation({
        mutationFn: reorderAdminModels,
        ...handlers('Order saved'),
    });
    const remove = useMutation({
        mutationFn: deleteAdminModel,
        ...handlers('Model removed'),
    });

    function openEditor(target: EditorTarget) {
        setEditor((e) => ({ open: true, target, session: e.session + 1 }));
    }

    const models = data ?? [];
    const countOf = (p: ModelProvider) => models.filter((m) => m.provider === p).length;
    // Rows that moved between OpenCode and Claude can share a sort_order;
    // the model id breaks the tie so the order never shuffles on refetch.
    const list = [...models].sort(
        (a, b) => a.sort_order - b.sort_order || a.model_id.localeCompare(b.model_id),
    );

    function move(list: AdminModel[], index: number, direction: -1 | 1) {
        const next = [...list];
        const target = index + direction;
        if (target < 0 || target >= next.length) return;
        [next[index], next[target]] = [next[target], next[index]];
        reorder.mutate(next.map((m) => m.id));
    }

    return (
        <div className="space-y-8">
            <PageHead
                title="Models"
                lede="The Paperstack models people choose from: served on our keys, from the OpenCode Go plan or the Claude API credits, and charged to their credits. Changes take effect on the next request — there is no deploy step."
                count={
                    models.length
                        ? `${models.length} in catalog · ${countOf('opencode')} OpenCode · ${countOf('anthropic')} Claude`
                        : undefined
                }
                actions={
                    <Button
                        size="sm"
                        aria-label="Add a model"
                        onClick={() => openEditor({ mode: 'add' })}
                    >
                        <Plus className="mr-1.5 h-4 w-4" aria-hidden="true" />
                        Add model
                    </Button>
                }
            />

            {isError && <ErrorNote message="Couldn't load the catalog." onRetry={refetch} />}
            {isPending && <LoadingRows rows={6} />}

            {!isPending && !isError && (
                        <section className="space-y-3">
                            {list.length === 0 ? (
                                <Empty>No models yet. Add one to make it selectable.</Empty>
                            ) : (
                                <Grid>
                                    <table className="w-full border-collapse text-sm">
                                        <GridHead>
                                            <tr>
                                                <Th className="w-16">Order</Th>
                                                <Th className="min-w-56">Model</Th>
                                                <Th className="whitespace-nowrap">Answered by</Th>
                                                <Th className="w-20">Credits</Th>
                                                <Th className="w-28 whitespace-nowrap">
                                                    Available to
                                                </Th>
                                                <Th className="w-20">Enabled</Th>
                                                <Th className="w-28">Default</Th>
                                                <Th className="w-16">
                                                    <span className="sr-only">Edit</span>
                                                </Th>
                                            </tr>
                                        </GridHead>
                                        <tbody>
                                            {list.map((model, i) => (
                                                <Tr key={model.id} flagged={!model.enabled}>
                                                    <Td>
                                                        <div className="flex items-center gap-0.5">
                                                            <Mono className="w-5 text-[hsl(var(--admin-quiet))]">
                                                                {String(i + 1).padStart(2, '0')}
                                                            </Mono>
                                                            <div className="flex flex-col">
                                                                <button
                                                                    type="button"
                                                                    aria-label={`Move ${model.label} up`}
                                                                    disabled={i === 0}
                                                                    onClick={() => move(list, i, -1)}
                                                                    className="rounded p-0.5 text-[hsl(var(--admin-quiet))] hover:text-foreground disabled:opacity-25 disabled:hover:text-[hsl(var(--admin-quiet))] focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-ring"
                                                                >
                                                                    <ChevronUp className="h-3 w-3" />
                                                                </button>
                                                                <button
                                                                    type="button"
                                                                    aria-label={`Move ${model.label} down`}
                                                                    disabled={i === list.length - 1}
                                                                    onClick={() => move(list, i, 1)}
                                                                    className="rounded p-0.5 text-[hsl(var(--admin-quiet))] hover:text-foreground disabled:opacity-25 disabled:hover:text-[hsl(var(--admin-quiet))] focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-ring"
                                                                >
                                                                    <ChevronDown className="h-3 w-3" />
                                                                </button>
                                                            </div>
                                                        </div>
                                                    </Td>
                                                    <Td>
                                                        <div className="flex items-baseline gap-2">
                                                            <span className="font-medium text-foreground">
                                                                {model.label}
                                                            </span>
                                                            <Mono className="text-xs text-[hsl(var(--admin-quiet))]">
                                                                {model.model_id}
                                                            </Mono>
                                                        </div>
                                                        {model.description && (
                                                            <p
                                                                className="mt-0.5 max-w-[24rem] truncate text-xs text-[hsl(var(--admin-quiet))]"
                                                                title={model.description}
                                                            >
                                                                {model.description}
                                                            </p>
                                                        )}
                                                    </Td>
                                                            <Td>
                                                                <ServingChain
                                                                    model={model}
                                                                    groups={upstream}
                                                                    globalFallback={globalFallback}
                                                                />
                                                            </Td>
                                                            <Td>
                                                                <Mono>{model.credit_multiplier}×</Mono>
                                                            </Td>
                                                            <Td>
                                                                {model.min_tier === 'paid' ? (
                                                                    <span className="text-xs text-foreground">
                                                                        Paid only
                                                                    </span>
                                                                ) : (
                                                                    <span className="text-xs text-[hsl(var(--admin-quiet))]">
                                                                        Everyone
                                                                    </span>
                                                                )}
                                                            </Td>
                                                    <Td>
                                                        <Switch
                                                            checked={model.enabled}
                                                            aria-label={`${model.enabled ? 'Disable' : 'Enable'} ${model.label}`}
                                                            onCheckedChange={(enabled) =>
                                                                update.mutate({ id: model.id, enabled })
                                                            }
                                                        />
                                                    </Td>
                                                    <Td>
                                                        {model.is_provider_default ? (
                                                            <Chip tone="neutral">
                                                                <Star
                                                                    className="h-2.5 w-2.5 fill-current"
                                                                    aria-hidden="true"
                                                                />
                                                                Default
                                                            </Chip>
                                                        ) : (
                                                            <button
                                                                type="button"
                                                                onClick={() =>
                                                                    update.mutate({
                                                                        id: model.id,
                                                                        is_provider_default: true,
                                                                    })
                                                                }
                                                                className="whitespace-nowrap text-xs text-[hsl(var(--admin-quiet))] underline underline-offset-4 hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
                                                            >
                                                                Make default
                                                            </button>
                                                        )}
                                                    </Td>
                                                    <Td className="text-right">
                                                        <Button
                                                            variant="outline"
                                                            className="h-7 px-2.5 text-xs"
                                                            aria-label={`Edit ${model.label}`}
                                                            onClick={() =>
                                                                openEditor({ mode: 'edit', model })
                                                            }
                                                        >
                                                            Edit
                                                        </Button>
                                                    </Td>
                                                </Tr>
                                            ))}
                                        </tbody>
                                    </table>
                                </Grid>
                            )}

                            <p className="text-xs text-[hsl(var(--admin-quiet))]">
                                Models on people’s own OpenRouter or OpenCode keys aren’t listed
                                here: they pick those from the provider’s own list in Settings.
                                Their usage shows on the dashboard under each provider.
                            </p>
                        </section>
            )}

            <ModelEditor
                open={editor.open}
                target={editor.target}
                session={editor.session}
                onOpenChange={(open) => setEditor((e) => ({ ...e, open }))}
                onRemove={(model) => {
                    setEditor((e) => ({ ...e, open: false }));
                    setPendingDelete(model);
                }}
            />

            <Dialog
                open={pendingDelete !== null}
                onOpenChange={(open) => !open && setPendingDelete(null)}
            >
                <DialogContent className="admin-scope">
                    <DialogHeader>
                        <DialogTitle>Remove {pendingDelete?.label}?</DialogTitle>
                        <DialogDescription asChild>
                            <div className="space-y-2 text-sm">
                                <p>
                                    Anyone who selected{' '}
                                    <Mono>{pendingDelete?.model_id}</Mono> falls back to the
                                    provider default on their next request.
                                </p>
                                <p>
                                    Disabling keeps the row and its history. Removing is permanent.
                                </p>
                            </div>
                        </DialogDescription>
                    </DialogHeader>
                    <DialogFooter>
                        <Button variant="ghost" onClick={() => setPendingDelete(null)}>
                            Keep it
                        </Button>
                        <Button
                            variant="destructive"
                            disabled={remove.isPending}
                            onClick={() => pendingDelete && remove.mutate(pendingDelete.id)}
                        >
                            {remove.isPending ? 'Removing…' : 'Remove model'}
                        </Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>
        </div>
    );
}
