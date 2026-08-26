import { useState } from 'react';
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
} from '@/api/admin';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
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
    const handlers = useModelMutation(() => {
        setAdding(false);
        setPendingDelete(null);
    });

    const { data, isPending, isError, refetch } = useQuery({
        queryKey: ['admin', 'models'],
        queryFn: fetchAdminModels,
    });

    const update = useMutation({
        mutationFn: ({ id, ...patch }: { id: string } & Partial<AdminModel>) =>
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

    const models = data ?? [];
    const byProvider = (p: AdminModel['provider']) =>
        models.filter((m) => m.provider === p).sort((a, b) => a.sort_order - b.sort_order);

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
                        ? `${models.length} in catalog · ${byProvider('opencode').length} OpenCode · ${byProvider('openrouter').length} OpenRouter`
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
                (['opencode', 'openrouter'] as const).map((provider) => {
                    const list = byProvider(provider);
                    return (
                        <section key={provider} className="space-y-3">
                            <div className="flex items-baseline gap-3">
                                <h2 className="admin-eyebrow text-foreground">
                                    {provider === 'opencode' ? 'OpenCode Go' : 'OpenRouter'}
                                </h2>
                                <p className="text-xs text-[hsl(var(--admin-quiet))]">
                                    {provider === 'opencode'
                                        ? 'Served on the in-house subscription. Counts against daily quotas.'
                                        : 'Served with each user’s own key. Never counts against quotas.'}
                                </p>
                            </div>

                            {list.length === 0 ? (
                                <Empty>
                                    No {provider === 'opencode' ? 'OpenCode' : 'OpenRouter'} models
                                    yet. Add one to make it selectable.
                                </Empty>
                            ) : (
                                <Grid>
                                    <table className="w-full border-collapse text-sm">
                                        <GridHead>
                                            <tr>
                                                <Th className="w-16">Order</Th>
                                                <Th>Model</Th>
                                                <Th className="w-40">Availability</Th>
                                                <Th className="w-28">Enabled</Th>
                                                <Th className="w-28">Default</Th>
                                                <Th className="w-28">Tools</Th>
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
                                                    <Td>
                                                        <div className="flex flex-wrap gap-1">
                                                            {model.requires_byok ? (
                                                                <Chip tone="muted">Own key</Chip>
                                                            ) : (
                                                                <Chip
                                                                    tone={
                                                                        model.min_tier === 'paid'
                                                                            ? 'signal'
                                                                            : 'neutral'
                                                                    }
                                                                >
                                                                    {model.min_tier === 'paid'
                                                                        ? 'Paid only'
                                                                        : 'All tiers'}
                                                                </Chip>
                                                            )}
                                                        </div>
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
                                                                    provider === 'openrouter' &&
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
                                                                className="text-xs text-[hsl(var(--admin-quiet))] underline underline-offset-4 hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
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

                            {provider === 'openrouter' && (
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
    const [provider, setProvider] = useState<AdminModel['provider']>('opencode');
    const [label, setLabel] = useState('');
    const [description, setDescription] = useState('');
    const [paidOnly, setPaidOnly] = useState(false);

    const create = useMutation({ mutationFn: onSubmit, ...handlers });

    function reset() {
        setModelId('');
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
                        create.mutate({
                            model_id: modelId.trim(),
                            provider,
                            label: label.trim() || modelId.trim(),
                            description: description.trim(),
                            requires_byok: provider === 'openrouter',
                            min_tier: paidOnly ? 'paid' : 'free',
                        });
                    }}
                >
                    <div className="space-y-1.5">
                        <Label htmlFor="provider">Served by</Label>
                        <Select
                            value={provider}
                            onValueChange={(v) => setProvider(v as AdminModel['provider'])}
                        >
                            <SelectTrigger id="provider">
                                <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                                <SelectItem value="opencode">
                                    OpenCode Go — in-house key, uses quota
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
                            placeholder={
                                provider === 'opencode' ? 'deepseek-v4-flash' : 'vendor/model-name'
                            }
                            className="admin-mono"
                        />
                        <p className="text-xs text-[hsl(var(--admin-quiet))]">
                            Exactly as the provider spells it. This is what gets sent upstream.
                        </p>
                    </div>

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

                    {provider === 'opencode' && (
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
