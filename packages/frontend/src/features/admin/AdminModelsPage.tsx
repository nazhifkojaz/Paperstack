import { useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronDown, ChevronUp, Plus, Star, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import {
    createAdminModel,
    deleteAdminModel,
    fetchAdminModels,
    reorderAdminModels,
    updateAdminModel,
    type AdminModel,
    type AdminModelUpdate,
    type AppKeyProvider,
    type ModelProvider,
} from '@/api/admin';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Switch } from '@/components/ui/switch';
import { cn } from '@/lib/utils';
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from '@/components/ui/dialog';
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
    Grid,
    GridHead,
    LoadingRows,
    Mono,
    PageHead,
    Td,
    Th,
    Tr,
} from './components/AdminPrimitives';

/**
 * A text cell that commits on blur or Enter and reverts on Escape.
 *
 * Both fields it serves — the upstream id a branded model points at, and that
 * model's credit price — are values an operator changes in response to
 * something (a provider deprecation, a bill), one row at a time. A dialog per
 * edit would be ceremony; a switch can't hold a string. Committing on blur
 * keeps the table itself the editor.
 *
 * The draft lives in state seeded from `value`, so callers must pass a `key`
 * that includes `value`: when a save lands and the query refetches, the
 * remount is what discards the now-stale draft. Focus is already gone by then
 * — the commit happened on blur.
 */
function InlineField({
    value,
    onCommit,
    placeholder,
    label,
    className,
    type = 'text',
}: {
    value: string;
    onCommit: (next: string) => void;
    placeholder?: string;
    label: string;
    className?: string;
    type?: 'text' | 'number';
}) {
    const [draft, setDraft] = useState(value);
    // Escape blurs to leave the field, and blur is what commits — so it has to
    // say so out of band. Reverting `draft` instead would not be seen by the
    // blur handler, which still closes over this render's value.
    const abandoned = useRef(false);

    return (
        <Input
            type={type}
            aria-label={label}
            value={draft}
            placeholder={placeholder}
            onChange={(e) => setDraft(e.target.value)}
            onBlur={() => {
                if (abandoned.current) {
                    abandoned.current = false;
                    setDraft(value);
                    return;
                }
                if (draft.trim() === value.trim()) return;
                onCommit(draft.trim());
            }}
            onKeyDown={(e) => {
                if (e.key === 'Enter') {
                    e.preventDefault();
                    e.currentTarget.blur();
                } else if (e.key === 'Escape') {
                    abandoned.current = true;
                    e.currentTarget.blur();
                }
            }}
            className={cn('admin-mono h-7 px-2 text-xs', className)}
        />
    );
}

const PROVIDER_NAME: Record<ModelProvider, string> = {
    opencode: 'OpenCode',
    anthropic: 'Claude',
    openrouter: 'OpenRouter',
};

/**
 * The catalog is grouped by who pays for a request, not by vendor. OpenCode
 * and Claude rows are both served on our keys and charged against users'
 * credits, share one default, and are offered in one order, so they sit in
 * one table where a row can move from one provider to the other.
 */
const SECTIONS = [
    {
        key: 'in-house',
        providers: ['opencode', 'anthropic'] as ModelProvider[],
        title: 'In-house',
        blurb: 'Served on our keys: the OpenCode Go plan or the Claude API credits. Users pick the name; each row says which model answers and which OpenCode model takes over when it can’t. Credits are what a request costs them.',
        empty: 'No in-house models yet. Add one to make it selectable.',
    },
    {
        key: 'openrouter',
        providers: ['openrouter'] as ModelProvider[],
        title: 'OpenRouter',
        blurb: 'Served with each user’s own key. Never counts against credits.',
        empty: 'No OpenRouter models yet. Add one to make it selectable.',
    },
] as const;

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

export function AdminModelsPage() {
    const [adding, setAdding] = useState(false);
    const [pendingDelete, setPendingDelete] = useState<AdminModel | null>(null);
    const [moving, setMoving] = useState<AdminModel | null>(null);
    const handlers = useModelMutation(() => {
        setAdding(false);
        setPendingDelete(null);
    });
    const queryClient = useQueryClient();

    const { data, isPending, isError, refetch } = useQuery({
        queryKey: ['admin', 'models'],
        queryFn: fetchAdminModels,
    });

    const update = useMutation({
        mutationFn: ({ id, ...patch }: { id: string } & AdminModelUpdate) =>
            updateAdminModel(id, patch),
        ...handlers('Model updated'),
    });
    // Its own mutation so the toast can name the move, the way the button did.
    const moveProvider = useMutation({
        mutationFn: ({ id, ...patch }: { id: string } & AdminModelUpdate) =>
            updateAdminModel(id, patch),
        onSuccess: (_row, vars) => {
            queryClient.invalidateQueries({ queryKey: ['admin'] });
            toast.success(`Moved to ${PROVIDER_NAME[vars.provider ?? 'opencode']}`);
            setMoving(null);
        },
        onError: (err: Error) => toast.error(err.message),
    });
    const reorder = useMutation({
        mutationFn: reorderAdminModels,
        ...handlers('Order saved'),
    });
    const remove = useMutation({
        mutationFn: deleteAdminModel,
        ...handlers('Model removed'),
    });

    const models = data ?? [];
    const countOf = (p: ModelProvider) => models.filter((m) => m.provider === p).length;
    // Rows that moved between OpenCode and Claude can share a sort_order;
    // the model id breaks the tie so the order never shuffles on refetch.
    const inSection = (providers: readonly ModelProvider[]) =>
        models
            .filter((m) => providers.includes(m.provider))
            .sort(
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
                lede="The catalog people choose from. Changes take effect on the next request — there is no deploy step."
                count={
                    models.length
                        ? `${models.length} in catalog · ${countOf('opencode')} OpenCode · ${countOf('anthropic')} Claude · ${countOf('openrouter')} OpenRouter`
                        : undefined
                }
                actions={
                    <Button size="sm" onClick={() => setAdding(true)}>
                        <Plus className="mr-1.5 h-4 w-4" aria-hidden="true" />
                        Add model
                    </Button>
                }
            />

            {isError && <ErrorNote message="Couldn't load the catalog." onRetry={refetch} />}
            {isPending && <LoadingRows rows={6} />}

            {!isPending &&
                !isError &&
                SECTIONS.map((section) => {
                    const list = inSection(section.providers);
                    const inHouse = section.key === 'in-house';
                    return (
                        <section key={section.key} className="space-y-3">
                            <div className="flex items-baseline gap-3">
                                <h2 className="admin-eyebrow shrink-0 text-foreground">
                                    {section.title}
                                </h2>
                                <p className="text-xs text-[hsl(var(--admin-quiet))]">
                                    {section.blurb}
                                </p>
                            </div>

                            {list.length === 0 ? (
                                <Empty>{section.empty}</Empty>
                            ) : (
                                <Grid>
                                    <table className="w-full border-collapse text-sm">
                                        <GridHead>
                                            <tr>
                                                <Th className="w-16">Order</Th>
                                                <Th className="min-w-52">Model</Th>
                                                {inHouse && <Th className="w-68">Served by</Th>}
                                                <Th className="w-24">Credits</Th>
                                                <Th className="w-28 whitespace-nowrap">
                                                    {inHouse ? 'Paid only' : 'Availability'}
                                                </Th>
                                                <Th className="w-24">Enabled</Th>
                                                <Th className="w-28">Default</Th>
                                                <Th className="w-20">Tools</Th>
                                                <Th className="w-14" />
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
                                                        <Mono className="block font-medium text-foreground">
                                                            {model.model_id}
                                                        </Mono>
                                                        <span className="mt-0.5 block text-xs text-[hsl(var(--admin-quiet))]">
                                                            {model.label}
                                                            {model.description && ` — ${model.description}`}
                                                        </span>
                                                    </Td>
                                                    {inHouse && (
                                                        <>
                                                            <Td>
                                                                {/* A floor, not a hint: in auto table layout the
                                                                    column would otherwise give up its width and crush
                                                                    both ids. Below it the grid scrolls instead. */}
                                                                <div className="min-w-64">
                                                                    <div className="flex items-baseline gap-2 whitespace-nowrap">
                                                                        <span className="text-xs font-medium text-foreground">
                                                                            {PROVIDER_NAME[model.provider]}
                                                                        </span>
                                                                        <button
                                                                            type="button"
                                                                            onClick={() => setMoving(model)}
                                                                            className="text-xs text-[hsl(var(--admin-quiet))] underline underline-offset-4 hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
                                                                        >
                                                                            Move to{' '}
                                                                            {model.provider === 'anthropic'
                                                                                ? 'OpenCode'
                                                                                : 'Claude'}
                                                                        </button>
                                                                    </div>
                                                                    {/* The serving chain: who answers, then who takes over. */}
                                                                    <div className="mt-1.5 grid grid-cols-[3.75rem_1fr] items-center gap-x-2 gap-y-1">
                                                                        <span className="text-xs text-[hsl(var(--admin-quiet))]">
                                                                            Model
                                                                        </span>
                                                                        <InlineField
                                                                            key={model.upstream_model ?? ''}
                                                                            label={`Upstream model for ${model.label}`}
                                                                            value={model.upstream_model ?? ''}
                                                                            placeholder={model.model_id}
                                                                            onCommit={(next) =>
                                                                                update.mutate({
                                                                                    id: model.id,
                                                                                    upstream_model: next || null,
                                                                                })
                                                                            }
                                                                        />
                                                                        <span className="text-xs text-[hsl(var(--admin-quiet))]">
                                                                            Fallback
                                                                        </span>
                                                                        <InlineField
                                                                            key={model.fallback_model ?? ''}
                                                                            label={`Fallback model for ${model.label}`}
                                                                            value={model.fallback_model ?? ''}
                                                                            placeholder="Global fallback"
                                                                            onCommit={(next) =>
                                                                                update.mutate({
                                                                                    id: model.id,
                                                                                    fallback_model: next || null,
                                                                                })
                                                                            }
                                                                        />
                                                                    </div>
                                                                </div>
                                                            </Td>
                                                        </>
                                                    )}
                                                    <Td>
                                                        {model.requires_byok ? (
                                                            <span
                                                                className="text-xs text-[hsl(var(--admin-quiet))]"
                                                                title="BYOK models spend the user's own key, never credits."
                                                            >
                                                                —
                                                            </span>
                                                        ) : (
                                                            <InlineField
                                                                key={String(model.credit_multiplier)}
                                                                type="number"
                                                                label={`Credit multiplier for ${model.label}`}
                                                                value={String(model.credit_multiplier)}
                                                                onCommit={(next) => {
                                                                    const parsed = Number(next);
                                                                    if (!Number.isFinite(parsed) || parsed <= 0) {
                                                                        toast.error('Credit multiplier must be greater than 0');
                                                                        return;
                                                                    }
                                                                    update.mutate({
                                                                        id: model.id,
                                                                        credit_multiplier: parsed,
                                                                    });
                                                                }}
                                                                className="w-20"
                                                            />
                                                        )}
                                                    </Td>
                                                    <Td>
                                                        {model.requires_byok ? (
                                                            <Chip tone="muted">Own key</Chip>
                                                        ) : (
                                                            <Switch
                                                                checked={model.min_tier === 'paid'}
                                                                aria-label={`Paid tier only for ${model.label}`}
                                                                onCheckedChange={(paid) =>
                                                                    update.mutate({
                                                                        id: model.id,
                                                                        min_tier: paid ? 'paid' : 'free',
                                                                    })
                                                                }
                                                            />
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
                                                            <Chip
                                                                tone={
                                                                    model.provider === 'openrouter' &&
                                                                    !model.model_id.endsWith(':free')
                                                                        ? 'signal'
                                                                        : 'neutral'
                                                                }
                                                            >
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
                                                    <Td>
                                                        <Switch
                                                            checked={model.supports_tools}
                                                            aria-label={`${
                                                                model.supports_tools
                                                                    ? 'Disable tool calling for'
                                                                    : 'Enable tool calling for'
                                                            } ${model.label}`}
                                                            onCheckedChange={(supports_tools) =>
                                                                update.mutate({ id: model.id, supports_tools })
                                                            }
                                                        />
                                                    </Td>
                                                    <Td>
                                                        <button
                                                            type="button"
                                                            aria-label={`Remove ${model.label}`}
                                                            onClick={() => setPendingDelete(model)}
                                                            className="rounded p-1 text-[hsl(var(--admin-quiet))] transition-colors hover:text-destructive focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-destructive"
                                                        >
                                                            <Trash2 className="h-3.5 w-3.5" />
                                                        </button>
                                                    </Td>
                                                </Tr>
                                            ))}
                                        </tbody>
                                    </table>
                                </Grid>
                            )}

                            {section.key === 'openrouter' && (
                                <p className="text-xs text-[hsl(var(--admin-quiet))]">
                                    With no default flagged, OpenRouter falls back to a{' '}
                                    <Mono>:free</Mono> slug that isn’t in this list. Flagging a
                                    metered model here bills BYOK users who haven’t picked one.
                                </p>
                            )}
                        </section>
                    );
                })}

            <AddModelDialog
                open={adding}
                onOpenChange={setAdding}
                onSubmit={(values) => createAdminModel(values)}
                handlers={handlers('Model added')}
            />

            {/* Keyed by row so each open starts from that row's values. */}
            <MoveProviderDialog
                key={moving?.id ?? 'closed'}
                model={moving}
                pending={moveProvider.isPending}
                onClose={() => setMoving(null)}
                onMove={(patch) => moving && moveProvider.mutate({ id: moving.id, ...patch })}
            />

            <Dialog
                open={pendingDelete !== null}
                onOpenChange={(open) => !open && setPendingDelete(null)}
            >
                <DialogContent>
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

/**
 * Moves an in-house model between OpenCode and Claude.
 *
 * A dialog rather than a select in the row, because the move is only safe
 * as one edit: switching the provider while the old upstream id is still in
 * place would send an OpenCode id to Claude (or the reverse) until someone
 * fixed the next field. Users keep the name they picked either way.
 *
 * Moving to Claude prefills the fallback with the model the row serves
 * today, which is almost always the right answer: when the Claude credits
 * run out, people get the model they had before. Moving back prefills the
 * OpenCode model from that same fallback.
 */
function MoveProviderDialog({
    model,
    pending,
    onClose,
    onMove,
}: {
    model: AdminModel | null;
    pending: boolean;
    onClose: () => void;
    onMove: (patch: {
        provider: AppKeyProvider;
        upstream_model: string;
        fallback_model: string | null;
    }) => void;
}) {
    const toClaude = model?.provider !== 'anthropic';
    const target: AppKeyProvider = toClaude ? 'anthropic' : 'opencode';
    const [upstream, setUpstream] = useState(toClaude ? '' : (model?.fallback_model ?? ''));
    const [fallback, setFallback] = useState(
        toClaude ? (model?.upstream_model ?? model?.model_id ?? '') : '',
    );
    const destination = PROVIDER_NAME[target];

    return (
        <Dialog open={model !== null} onOpenChange={(open) => !open && onClose()}>
            <DialogContent className="sm:max-w-lg">
                <DialogHeader>
                    <DialogTitle>
                        Move {model?.label} to {destination}
                    </DialogTitle>
                    <DialogDescription>
                        {toClaude
                            ? 'Claude answers on the Max plan’s monthly API credits. When they run out, or Claude can’t answer, the fallback model takes over and users don’t see an error.'
                            : 'OpenCode answers on the Go plan from the next request.'}
                    </DialogDescription>
                </DialogHeader>

                <form
                    className="space-y-4"
                    onSubmit={(e) => {
                        e.preventDefault();
                        onMove({
                            provider: target,
                            upstream_model: upstream.trim(),
                            fallback_model: fallback.trim() || null,
                        });
                    }}
                >
                    <div className="space-y-1.5">
                        <Label htmlFor="move-upstream">{destination} model</Label>
                        <Input
                            id="move-upstream"
                            required
                            value={upstream}
                            onChange={(e) => setUpstream(e.target.value)}
                            placeholder={toClaude ? 'claude-haiku-5-5' : 'deepseek-v4-flash'}
                            className="admin-mono"
                        />
                        <p className="text-xs text-[hsl(var(--admin-quiet))]">
                            Sent upstream exactly as written. People keep seeing “{model?.label}”.
                        </p>
                    </div>

                    <div className="space-y-1.5">
                        <Label htmlFor="move-fallback">Falls back to</Label>
                        <Input
                            id="move-fallback"
                            value={fallback}
                            onChange={(e) => setFallback(e.target.value)}
                            placeholder="Global fallback"
                            className="admin-mono"
                        />
                        <p className="text-xs text-[hsl(var(--admin-quiet))]">
                            {toClaude
                                ? 'An OpenCode model. Prefilled with the one it serves today.'
                                : 'An OpenCode model, for when the one above can’t answer. Leave it blank to use the global fallback.'}
                        </p>
                    </div>

                    <DialogFooter>
                        <Button type="button" variant="ghost" onClick={onClose}>
                            Cancel
                        </Button>
                        <Button type="submit" disabled={!upstream.trim() || pending}>
                            {pending ? 'Moving…' : `Move to ${destination}`}
                        </Button>
                    </DialogFooter>
                </form>
            </DialogContent>
        </Dialog>
    );
}

function AddModelDialog({
    open,
    onOpenChange,
    onSubmit,
    handlers,
}: {
    open: boolean;
    onOpenChange: (open: boolean) => void;
    onSubmit: (values: Record<string, unknown>) => Promise<AdminModel>;
    handlers: { onSuccess: () => void; onError: (err: Error) => void };
}) {
    const [modelId, setModelId] = useState('');
    const [upstreamModel, setUpstreamModel] = useState('');
    const [fallbackModel, setFallbackModel] = useState('');
    const [creditMultiplier, setCreditMultiplier] = useState('1');
    const [provider, setProvider] = useState<ModelProvider>('opencode');
    // OpenCode and Claude are both served on our keys: branded names,
    // fallbacks, credits and tiers apply to either.
    const appKey = provider !== 'openrouter';
    const [label, setLabel] = useState('');
    const [description, setDescription] = useState('');
    const [paidOnly, setPaidOnly] = useState(false);

    const create = useMutation({ mutationFn: onSubmit, ...handlers });

    function reset() {
        setModelId('');
        setUpstreamModel('');
        setFallbackModel('');
        setCreditMultiplier('1');
        setLabel('');
        setDescription('');
        setPaidOnly(false);
        setProvider('opencode');
    }

    return (
        <Dialog
            open={open}
            onOpenChange={(next) => {
                if (!next) reset();
                onOpenChange(next);
            }}
        >
            <DialogContent className="sm:max-w-lg">
                <DialogHeader>
                    <DialogTitle>Add model</DialogTitle>
                    <DialogDescription>
                        It becomes selectable as soon as you save.
                    </DialogDescription>
                </DialogHeader>

                <form
                    className="space-y-4"
                    onSubmit={(e) => {
                        e.preventDefault();
                        const multiplier = Number(creditMultiplier);
                        if (!Number.isFinite(multiplier) || multiplier <= 0) {
                            toast.error('Credit multiplier must be greater than 0');
                            return;
                        }
                        create.mutate({
                            model_id: modelId.trim(),
                            upstream_model:
                                appKey && upstreamModel.trim() ? upstreamModel.trim() : null,
                            fallback_model:
                                appKey && fallbackModel.trim() ? fallbackModel.trim() : null,
                            provider,
                            label: label.trim() || modelId.trim(),
                            description: description.trim(),
                            requires_byok: provider === 'openrouter',
                            min_tier: paidOnly ? 'paid' : 'free',
                            credit_multiplier: multiplier,
                        });
                    }}
                >
                    <div className="space-y-1.5">
                        <Label htmlFor="provider">Served by</Label>
                        <Select
                            value={provider}
                            onValueChange={(v) => setProvider(v as ModelProvider)}
                        >
                            <SelectTrigger id="provider">
                                <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                                <SelectItem value="opencode">
                                    OpenCode Go — in-house key, uses quota
                                </SelectItem>
                                <SelectItem value="anthropic">
                                    Claude — Max plan API credits, uses quota
                                </SelectItem>
                                <SelectItem value="openrouter">
                                    OpenRouter — user’s own key
                                </SelectItem>
                            </SelectContent>
                        </Select>
                    </div>

                    <div className="space-y-1.5">
                        <Label htmlFor="model-id">Model ID</Label>
                        <Input
                            id="model-id"
                            required
                            value={modelId}
                            onChange={(e) => setModelId(e.target.value)}
                            placeholder={appKey ? 'paper-fast' : 'vendor/model-name'}
                            className="admin-mono"
                        />
                        <p className="text-xs text-[hsl(var(--admin-quiet))]">
                            {appKey
                                ? 'What users select and what their saved preference stores. Leave “sent upstream” blank to send this id to the provider unchanged.'
                                : 'Exactly as the provider spells it. This is what gets sent upstream.'}
                        </p>
                    </div>

                    {appKey && (
                        <div className="space-y-1.5">
                            <Label htmlFor="upstream-model">Sent upstream</Label>
                            <Input
                                id="upstream-model"
                                value={upstreamModel}
                                onChange={(e) => setUpstreamModel(e.target.value)}
                                placeholder={
                                    provider === 'anthropic' ? 'claude-haiku-5-5' : 'deepseek-v4-flash'
                                }
                                className="admin-mono"
                            />
                            <p className="text-xs text-[hsl(var(--admin-quiet))]">
                                Optional. Set it to publish a branded name, then re-point it later
                                without touching anyone’s saved preference.
                            </p>
                        </div>
                    )}

                    {appKey && (
                        <div className="space-y-1.5">
                            <Label htmlFor="fallback-model">Falls back to</Label>
                            <Input
                                id="fallback-model"
                                value={fallbackModel}
                                onChange={(e) => setFallbackModel(e.target.value)}
                                placeholder="Global fallback"
                                className="admin-mono"
                            />
                            <p className="text-xs text-[hsl(var(--admin-quiet))]">
                                Optional. The OpenCode model that answers when this one’s provider
                                can’t{provider === 'anthropic' ? ', including when the Claude credits run out' : ''}.
                            </p>
                        </div>
                    )}

                    <div className="space-y-1.5">
                        <Label htmlFor="label">Name people see</Label>
                        <Input
                            id="label"
                            value={label}
                            onChange={(e) => setLabel(e.target.value)}
                            placeholder="DeepSeek V4 Flash"
                        />
                    </div>

                    <div className="space-y-1.5">
                        <Label htmlFor="description">Description</Label>
                        <Input
                            id="description"
                            value={description}
                            onChange={(e) => setDescription(e.target.value)}
                            placeholder="Fast, good for everyday questions"
                        />
                    </div>

                    {appKey && (
                        <div className="space-y-1.5">
                            <Label htmlFor="credit-multiplier">Credits per request</Label>
                            <Input
                                id="credit-multiplier"
                                type="number"
                                min="0.01"
                                step="0.5"
                                value={creditMultiplier}
                                onChange={(e) => setCreditMultiplier(e.target.value)}
                                className="admin-mono w-28"
                            />
                            <p className="text-xs text-[hsl(var(--admin-quiet))]">
                                Multiplier on the tokens a request spends. 1 is the baseline; a
                                model that costs us triple should read 3.
                            </p>
                        </div>
                    )}

                    {appKey && (
                        <div className="flex items-start justify-between gap-4 border border-[hsl(var(--admin-rule))] px-3 py-2.5">
                            <div>
                                <Label htmlFor="paid-only" className="text-sm">
                                    Paid tier only
                                </Label>
                                <p className="mt-0.5 text-xs text-[hsl(var(--admin-quiet))]">
                                    Free-tier users won’t see it or be able to select it.
                                </p>
                            </div>
                            <Switch id="paid-only" checked={paidOnly} onCheckedChange={setPaidOnly} />
                        </div>
                    )}

                    <DialogFooter>
                        <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
                            Cancel
                        </Button>
                        <Button type="submit" disabled={!modelId.trim() || create.isPending}>
                            {create.isPending ? 'Adding…' : 'Add model'}
                        </Button>
                    </DialogFooter>
                </form>
            </DialogContent>
        </Dialog>
    );
}
