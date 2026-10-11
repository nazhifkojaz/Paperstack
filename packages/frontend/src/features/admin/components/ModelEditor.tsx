import { useId, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import {
    createAdminModel,
    updateAdminModel,
    type AdminModel,
    type AdminModelCreate,
    type AdminModelUpdate,
    type AppKeyProvider,
} from '@/api/admin';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Switch } from '@/components/ui/switch';
import { Textarea } from '@/components/ui/textarea';
import {
    Sheet,
    SheetContent,
    SheetDescription,
    SheetFooter,
    SheetHeader,
    SheetTitle,
} from '@/components/ui/sheet';
import { Eyebrow, Mono } from './AdminPrimitives';
import {
    PROVIDER_NAME,
    listing,
    toGroup,
    useUpstreamModels,
    type PickedModel,
} from '../upstreamModels';
import { UpstreamPicker } from './UpstreamPicker';

export type EditorTarget =
    | { mode: 'edit'; model: AdminModel }
    | { mode: 'add'; section: 'in-house' | 'openrouter' };

/**
 * The one place a model is edited or added.
 *
 * The table reads; this panel writes. A row has around ten settings, and
 * editing them in place made the table a wall of inputs where every field
 * saved on its own. Here a change is reviewed as a whole and lands as one
 * PATCH, which is also what makes a provider move safe: the new provider,
 * its model and the fallback always travel together.
 *
 * `session` changes on every open, so each open starts from the row's
 * current values rather than a draft left over from the last one.
 */
export function ModelEditor({
    open,
    target,
    session,
    onOpenChange,
    onRemove,
}: {
    open: boolean;
    target: EditorTarget | null;
    session: number;
    onOpenChange: (open: boolean) => void;
    onRemove: (model: AdminModel) => void;
}) {
    return (
        <Sheet open={open} onOpenChange={onOpenChange}>
            {/* Portalled outside the console's root, so it carries the admin tokens itself. */}
            <SheetContent
                className="admin-scope flex w-full flex-col gap-0 p-0 focus:outline-none sm:max-w-[30rem]"
                // Focus the panel, not its first field: Radix would select the
                // name, and the next keystroke would replace it.
                onOpenAutoFocus={(e) => {
                    e.preventDefault();
                    (e.currentTarget as HTMLElement | null)?.focus();
                }}
            >
                {target && (
                    <EditorForm
                        key={session}
                        target={target}
                        onDone={() => onOpenChange(false)}
                        onRemove={onRemove}
                    />
                )}
            </SheetContent>
        </Sheet>
    );
}

const MULTIPLIER_MIN = 0.01;
const MULTIPLIER_MAX = 9999.99;

/** OpenRouter names models "Vendor: Model"; the vendor is already in the id. */
function suggestedLabel(name: string | null | undefined): string {
    return name ? name.replace(/^[^:]+:\s*/, '') : '';
}

function Hint({ children }: { children: React.ReactNode }) {
    return <p className="text-xs text-[hsl(var(--admin-quiet))]">{children}</p>;
}

/** Caution, not danger: the signal tone, which in this console means "check this". */
function Caution({ children }: { children: React.ReactNode }) {
    return (
        <p className="text-xs text-[hsl(38_92%_28%)] dark:text-[hsl(var(--admin-signal))]">
            {children}
        </p>
    );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
    return (
        <section className="space-y-4 border-t border-[hsl(var(--admin-rule))] px-6 py-5 first:border-t-0">
            <h3>
                <Eyebrow>{title}</Eyebrow>
            </h3>
            {children}
        </section>
    );
}

function ToggleRow({
    id,
    label,
    hint,
    checked,
    onCheckedChange,
}: {
    id: string;
    label: string;
    hint: string;
    checked: boolean;
    onCheckedChange: (checked: boolean) => void;
}) {
    return (
        <div className="flex items-start justify-between gap-6">
            <div className="space-y-1">
                <Label htmlFor={id}>{label}</Label>
                <Hint>{hint}</Hint>
            </div>
            <Switch id={id} checked={checked} onCheckedChange={onCheckedChange} />
        </div>
    );
}

function EditorForm({
    target,
    onDone,
    onRemove,
}: {
    target: EditorTarget;
    onDone: () => void;
    onRemove: (model: AdminModel) => void;
}) {
    const queryClient = useQueryClient();
    const model = target.mode === 'edit' ? target.model : null;
    const byok =
        target.mode === 'edit'
            ? target.model.provider === 'openrouter'
            : target.section === 'openrouter';
    const base = useId();
    const fid = (name: string) => `${base}-${name}`;

    const opencode = useUpstreamModels('opencode', !byok);
    const claude = useUpstreamModels('anthropic', !byok);
    // Only an add needs OpenRouter's catalog: a BYOK row's id never changes.
    const openrouter = useUpstreamModels('openrouter', byok && !model);
    const servingGroups = [toGroup('anthropic', claude), toGroup('opencode', opencode)];
    const fallbackGroup = toGroup('opencode', opencode);
    const openrouterGroup = toGroup('openrouter', openrouter);
    const globalFallback = opencode.data?.global_fallback ?? null;

    const [modelId, setModelId] = useState('');
    const [byokPick, setByokPick] = useState<PickedModel | null>(null);
    const [label, setLabel] = useState(model?.label ?? '');
    const [autoLabel, setAutoLabel] = useState('');
    const [description, setDescription] = useState(model?.description ?? '');
    const [primary, setPrimary] = useState<PickedModel | null>(
        model && !byok
            ? { provider: model.provider, id: model.upstream_model ?? model.model_id }
            : null,
    );
    const [fallback, setFallback] = useState<string | null>(model?.fallback_model ?? null);
    const [prefilled, setPrefilled] = useState(false);
    const [credits, setCredits] = useState(String(model?.credit_multiplier ?? 1));
    const [paidOnly, setPaidOnly] = useState(model?.min_tier === 'paid');
    const [tools, setTools] = useState(model?.supports_tools ?? false);

    const multiplier = Number(credits);
    const creditsError =
        !byok &&
        (credits.trim() === '' ||
            !Number.isFinite(multiplier) ||
            multiplier < MULTIPLIER_MIN ||
            multiplier > MULTIPLIER_MAX)
            ? `Use a number from ${MULTIPLIER_MIN} to ${MULTIPLIER_MAX}.`
            : null;

    function choosePrimary(next: PickedModel | null) {
        if (!next) return;
        // Moving to Claude: when the credits run out, people should get the
        // model they had before, so that is the natural fallback.
        if (next.provider === 'anthropic' && primary?.provider === 'opencode' && fallback === null) {
            setFallback(primary.id);
            setPrefilled(true);
        } else if (next.provider === 'opencode' && fallback === next.id) {
            setFallback(null);
            setPrefilled(false);
        }
        setPrimary(next);
    }

    function chooseByok(next: PickedModel | null) {
        setByokPick(next);
        const name = next && openrouterGroup.models.find((m) => m.id === next.id)?.name;
        const suggested = suggestedLabel(name) || next?.id || '';
        if (!label.trim() || label === autoLabel) {
            setLabel(suggested);
            setAutoLabel(suggested);
        }
    }

    function buildPatch(m: AdminModel): AdminModelUpdate {
        const patch: AdminModelUpdate = {};
        if (label.trim() !== m.label) patch.label = label.trim();
        if (description.trim() !== m.description) patch.description = description.trim();
        if (!byok && primary) {
            const servedId = m.upstream_model ?? m.model_id;
            if (primary.provider !== m.provider) {
                patch.provider = primary.provider as AppKeyProvider;
                patch.upstream_model = primary.id;
                patch.fallback_model = fallback;
            } else if (primary.id !== servedId) {
                patch.upstream_model = primary.id;
            }
            if (fallback !== m.fallback_model) patch.fallback_model = fallback;
            if (multiplier !== m.credit_multiplier) patch.credit_multiplier = multiplier;
            const tier = paidOnly ? 'paid' : 'free';
            if (tier !== m.min_tier) patch.min_tier = tier;
        }
        if (tools !== m.supports_tools) patch.supports_tools = tools;
        return patch;
    }

    function buildCreate(): Partial<AdminModelCreate> {
        if (byok) {
            const id = byokPick?.id ?? '';
            return {
                model_id: id,
                provider: 'openrouter',
                requires_byok: true,
                label: label.trim() || id,
                description: description.trim(),
                supports_tools: tools,
            };
        }
        return {
            model_id: modelId.trim(),
            provider: primary?.provider,
            upstream_model: primary?.id ?? null,
            fallback_model: fallback,
            requires_byok: false,
            label: label.trim() || modelId.trim(),
            description: description.trim(),
            credit_multiplier: multiplier,
            min_tier: paidOnly ? 'paid' : 'free',
            supports_tools: tools,
        };
    }

    const patch = model ? buildPatch(model) : null;
    const complete =
        label.trim() !== '' &&
        !creditsError &&
        (byok ? model !== null || byokPick !== null : primary !== null) &&
        (model !== null || byok || modelId.trim() !== '');
    const canSave = complete && (patch === null || Object.keys(patch).length > 0);

    const save = useMutation({
        mutationFn: () =>
            model && patch ? updateAdminModel(model.id, patch) : createAdminModel(buildCreate()),
        onSuccess: (row) => {
            queryClient.invalidateQueries({ queryKey: ['admin'] });
            toast.success(
                !model
                    ? 'Model added'
                    : patch?.provider
                      ? `${row.label} moved to ${PROVIDER_NAME[row.provider]}`
                      : 'Changes saved',
            );
            onDone();
        },
        onError: (err: Error) => toast.error(err.message),
    });

    const servedBy = primary ? PROVIDER_NAME[primary.provider] : null;
    const primaryState = primary
        ? listing(
              servingGroups.find((g) => g.provider === primary.provider),
              primary.id,
          )
        : 'unknown';
    const fallbackState = fallback ? listing(fallbackGroup, fallback) : 'unknown';
    const globalState = globalFallback ? listing(fallbackGroup, globalFallback) : 'unknown';

    const title = model
        ? `Edit ${model.label}`
        : byok
          ? 'Add an OpenRouter model'
          : 'Add an in-house model';

    return (
        <>
            <SheetHeader className="space-y-1.5 border-b border-[hsl(var(--admin-rule))] px-6 py-5 pr-12 text-left">
                <SheetTitle className="text-base">{title}</SheetTitle>
                <SheetDescription className="text-xs text-[hsl(var(--admin-quiet))]">
                    {model ? (
                        <>
                            <Mono className="text-xs text-foreground">{model.model_id}</Mono> is what
                            people’s saved choice stores, so it stays fixed.
                        </>
                    ) : byok ? (
                        'People pay for it with their own OpenRouter key. It’s selectable as soon as you add it.'
                    ) : (
                        'Served on our keys and charged to people’s credits. It’s selectable as soon as you add it.'
                    )}
                </SheetDescription>
            </SheetHeader>

            <form
                id={fid('form')}
                className="flex-1 overflow-y-auto"
                onSubmit={(e) => {
                    e.preventDefault();
                    if (canSave && !save.isPending) save.mutate();
                }}
            >
                <Section title="What people see">
                    {!model && !byok && (
                        <div className="space-y-1.5">
                            <Label htmlFor={fid('model-id')}>Model id</Label>
                            <Input
                                id={fid('model-id')}
                                value={modelId}
                                onChange={(e) => setModelId(e.target.value)}
                                placeholder="paper-ultra"
                                className="admin-mono"
                                autoComplete="off"
                                spellCheck={false}
                            />
                            <Hint>What people’s saved choice stores. It can’t change later.</Hint>
                        </div>
                    )}
                    {!model && byok && (
                        <div className="space-y-1.5">
                            <Label id={fid('byok-label')} htmlFor={fid('byok')}>
                                Model
                            </Label>
                            <UpstreamPicker
                                id={fid('byok')}
                                labelId={fid('byok-label')}
                                groups={[openrouterGroup]}
                                value={byokPick}
                                onChange={chooseByok}
                                placeholder="Pick an OpenRouter model"
                            />
                            <Hint>Sent to OpenRouter as written. It can’t change later.</Hint>
                        </div>
                    )}
                    <div className="space-y-1.5">
                        <Label htmlFor={fid('label')}>Name</Label>
                        <Input
                            id={fid('label')}
                            value={label}
                            onChange={(e) => setLabel(e.target.value)}
                            placeholder={byok ? 'GPT-5.5' : 'PaperUltra'}
                        />
                    </div>
                    <div className="space-y-1.5">
                        <Label htmlFor={fid('description')}>Description</Label>
                        <Textarea
                            id={fid('description')}
                            rows={2}
                            value={description}
                            onChange={(e) => setDescription(e.target.value)}
                            placeholder="Deepest reasoning, 5x credits"
                            className="resize-none"
                        />
                        <Hint>Shown under the name in the model picker.</Hint>
                    </div>
                </Section>

                {!byok && (
                    <Section title="What answers">
                        <div className="space-y-1.5">
                            <Label id={fid('primary-label')} htmlFor={fid('primary')}>
                                Answered by
                            </Label>
                            <UpstreamPicker
                                id={fid('primary')}
                                labelId={fid('primary-label')}
                                groups={servingGroups}
                                value={primary}
                                onChange={choosePrimary}
                            />
                            {primary?.provider === 'anthropic' && (
                                <Hint>Paid from the Max plan’s monthly API credits.</Hint>
                            )}
                            {primary?.provider === 'opencode' && (
                                <Hint>Paid from the OpenCode Go plan.</Hint>
                            )}
                            {primaryState === 'unlisted' && (
                                <Caution>
                                    {servedBy} doesn’t list this id, so requests to it may fail.
                                    Check the spelling.
                                </Caution>
                            )}
                            {primaryState === 'retiring' && (
                                <Caution>{servedBy} has announced this model’s retirement.</Caution>
                            )}
                        </div>

                        <div className="space-y-1.5">
                            <Label id={fid('fallback-label')} htmlFor={fid('fallback')}>
                                Falls back to
                            </Label>
                            <UpstreamPicker
                                id={fid('fallback')}
                                labelId={fid('fallback-label')}
                                groups={[fallbackGroup]}
                                value={fallback ? { provider: 'opencode', id: fallback } : null}
                                onChange={(next) => {
                                    setFallback(next?.id ?? null);
                                    setPrefilled(false);
                                }}
                                none={{
                                    label: 'Global fallback',
                                    detail: globalFallback ?? undefined,
                                }}
                            />
                            <Hint>
                                {primary?.provider === 'anthropic'
                                    ? 'Takes over when Claude can’t answer, including when the credits run out. People don’t see an error.'
                                    : 'Takes over when the model above can’t answer. People don’t see an error.'}
                                {prefilled && ' Filled in with the model it served before.'}
                            </Hint>
                            {fallback !== null &&
                                primary?.provider === 'opencode' &&
                                fallback === primary.id && (
                                    <Caution>
                                        That’s the model above, so it adds nothing when that model
                                        is down.
                                    </Caution>
                                )}
                            {fallbackState === 'unlisted' && (
                                <Caution>
                                    OpenCode doesn’t list this id, so it may not answer when it’s
                                    needed.
                                </Caution>
                            )}
                            {fallback === null && globalState === 'unlisted' && (
                                <Caution>
                                    OpenCode doesn’t list the global fallback,{' '}
                                    <Mono className="text-xs">{globalFallback}</Mono>, so this model
                                    has nothing working to fall back on. Pick one here, or change
                                    OPENCODE_FALLBACK_MODEL on the server.
                                </Caution>
                            )}
                        </div>
                    </Section>
                )}

                <Section title={byok ? 'Capabilities' : 'Cost and access'}>
                    {!byok && (
                        <div className="space-y-1.5">
                            <Label htmlFor={fid('credits')}>Credits</Label>
                            <div className="flex items-center gap-2">
                                <Input
                                    id={fid('credits')}
                                    type="number"
                                    inputMode="decimal"
                                    min={MULTIPLIER_MIN}
                                    max={MULTIPLIER_MAX}
                                    // Not a step of 0.5: steps count up from min, which
                                    // would make 1 and 2 invalid and block the submit.
                                    step="any"
                                    value={credits}
                                    onChange={(e) => setCredits(e.target.value)}
                                    aria-invalid={creditsError ? true : undefined}
                                    className="admin-mono w-24"
                                />
                                <span className="text-sm text-[hsl(var(--admin-quiet))]">
                                    × tokens
                                </span>
                            </div>
                            {creditsError ? (
                                <p className="text-xs text-destructive">{creditsError}</p>
                            ) : (
                                <Hint>
                                    A request costs people its tokens times this. 1 is the
                                    baseline; a model that costs us triple should read 3.
                                </Hint>
                            )}
                        </div>
                    )}
                    {!byok && (
                        <ToggleRow
                            id={fid('paid')}
                            label="Paid only"
                            hint="Free users can’t pick it, and anyone who already did gets the default instead."
                            checked={paidOnly}
                            onCheckedChange={setPaidOnly}
                        />
                    )}
                    <ToggleRow
                        id={fid('tools')}
                        label="Tool calling"
                        hint="Lets agent chat use it. Turn it on only after scripts/smoke_tool_calling.py passes for this model."
                        checked={tools}
                        onCheckedChange={setTools}
                    />
                </Section>
            </form>

            <SheetFooter className="flex-row items-center justify-between gap-2 border-t border-[hsl(var(--admin-rule))] px-6 py-4 sm:justify-between sm:space-x-0">
                {model ? (
                    <button
                        type="button"
                        onClick={() => onRemove(model)}
                        className="rounded text-sm text-destructive underline-offset-4 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-destructive"
                    >
                        Remove model
                    </button>
                ) : (
                    <span />
                )}
                <div className="flex gap-2">
                    <Button type="button" variant="ghost" onClick={onDone}>
                        Cancel
                    </Button>
                    <Button type="submit" form={fid('form')} disabled={!canSave || save.isPending}>
                        {model
                            ? save.isPending
                                ? 'Saving…'
                                : 'Save changes'
                            : save.isPending
                              ? 'Adding…'
                              : 'Add model'}
                    </Button>
                </div>
            </SheetFooter>
        </>
    );
}
