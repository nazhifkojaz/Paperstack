import { useId, useMemo } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { ModelPicker, type PickerGroup } from '@/components/model-picker/ModelPicker'
import {
    MODEL_SETTINGS_QUERY_KEYS,
    fetchApiKeys,
    fetchLLMPreferences,
    fetchModelSources,
    updateLLMPreferences,
    type KeyProvider,
    type LLMPreferences,
    type ModelChoice,
    type ModelSource,
    type SourceGroup,
} from '@/api/settings'
import { useAuthStore } from '@/stores/authStore'
import { creditBadgeLabel } from './creditCost'

type PickKey = keyof LLMPreferences

const PICKS: { key: PickKey; label: string; hint: string }[] = [
    { key: 'conversation', label: 'Chat and explain', hint: 'Answers as you read.' },
    {
        key: 'analysis',
        label: 'Highlights and summaries',
        hint: 'Runs in the background over whole papers.',
    },
]

const SOURCE_TITLE: Record<ModelSource, string> = {
    paperstack: 'Paperstack',
    openrouter: 'OpenRouter',
    'opencode-go': 'OpenCode Go',
    'opencode-zen': 'OpenCode Zen',
}

/** Who pays, as each group's note in the picker. */
const SOURCE_NOTE: Record<ModelSource, string> = {
    paperstack: 'your daily credits',
    openrouter: 'your key',
    'opencode-go': 'your plan',
    'opencode-zen': 'your balance',
}

/** Who pays, as the line under a picker once something is picked. */
const PAID_BY: Record<ModelSource, string> = {
    paperstack: 'Uses your daily credits.',
    openrouter: 'Billed to your OpenRouter key. No credits used.',
    'opencode-go': 'Uses your OpenCode Go plan. No credits used.',
    'opencode-zen': 'Billed to your OpenCode Zen balance. No credits used.',
}

/** An OpenCode key that's connected but doesn't reach this plan, and what to do. */
const MISSING_PLAN: Partial<Record<ModelSource, string>> = {
    'opencode-go': 'Your OpenCode key has no Go plan. Subscribe, then check the key again below.',
    'opencode-zen': 'Your OpenCode key has no Zen balance. Add credit, then check the key again below.',
}

const KEY_FOR: Record<ModelSource, KeyProvider | null> = {
    paperstack: null,
    openrouter: 'openrouter',
    'opencode-go': 'opencode',
    'opencode-zen': 'opencode',
}

/** OpenRouter names models "Vendor: Model"; the vendor is already in the id. */
function displayName(source: ModelSource, name: string | null): string | null {
    if (!name) return null
    return source === 'openrouter' ? name.replace(/^[^:]+:\s*/, '') : name
}

/**
 * The model for each kind of work, picked from one list grouped by who pays.
 *
 * Paperstack's own models come first and spend the daily credits; each of
 * your keys adds a group with that provider's whole list, which spends your
 * key instead. There's no switch between "our key" and "your key": the pick
 * says which. A provider you haven't connected shows one row that opens its
 * key form (`onConnect`).
 */
export function ModelChoices({
    only,
    onConnect,
}: {
    /** Show one pick only, e.g. analysis from the auto-highlight shortcut. */
    only?: PickKey
    onConnect?: (provider: KeyProvider) => void
}) {
    const queryClient = useQueryClient()
    const tier = useAuthStore((s) => s.user?.tier)
    const sources = useQuery({ queryKey: ['model-sources'], queryFn: fetchModelSources })
    const prefs = useQuery({ queryKey: ['llm-preferences'], queryFn: fetchLLMPreferences })
    const keys = useQuery({ queryKey: ['api-keys'], queryFn: fetchApiKeys })

    const save = useMutation({
        mutationFn: ({ pick, choice }: { pick: PickKey; choice: ModelChoice | null }) =>
            updateLLMPreferences({ [pick]: choice }),
        onMutate: async ({ pick, choice }) => {
            await queryClient.cancelQueries({ queryKey: ['llm-preferences'] })
            const previous = queryClient.getQueryData<LLMPreferences>(['llm-preferences'])
            if (previous) {
                queryClient.setQueryData<LLMPreferences>(['llm-preferences'], {
                    ...previous,
                    [pick]: choice ?? { source: 'paperstack', model: null },
                })
            }
            return { previous }
        },
        onError: (err: Error, _vars, context) => {
            if (context?.previous) {
                queryClient.setQueryData(['llm-preferences'], context.previous)
            }
            toast.error(err.message)
        },
        onSuccess: (saved, { pick }) => {
            queryClient.setQueryData(['llm-preferences'], saved)
            // Credits move only for Paperstack picks; the meter reads the sources.
            queryClient.invalidateQueries({ queryKey: MODEL_SETTINGS_QUERY_KEYS[3] })
            toast.success(`${PICKS.find((p) => p.key === pick)?.label} updated`)
        },
    })

    const groups = useMemo<PickerGroup[]>(() => {
        if (!sources.data) {
            return [
                {
                    key: 'paperstack',
                    title: SOURCE_TITLE.paperstack,
                    options: [],
                    loading: sources.isPending,
                    error: sources.isError ? 'Couldn’t load the models.' : null,
                },
            ]
        }
        return sources.data.map((group) => toPickerGroup(group, tier, keys.data, onConnect))
    }, [sources.data, sources.isPending, sources.isError, tier, keys.data, onConnect])

    const picks = only ? PICKS.filter((p) => p.key === only) : PICKS

    return (
        <div className="flex flex-col gap-4">
            {picks.map((pick) => (
                <Pick
                    key={pick.key}
                    pick={pick}
                    choice={prefs.data?.[pick.key]}
                    groups={groups}
                    sources={sources.data}
                    hasKey={(provider) => keys.data?.some((k) => k.provider === provider) ?? true}
                    onChange={(choice) => save.mutate({ pick: pick.key, choice })}
                />
            ))}
        </div>
    )
}

function toPickerGroup(
    group: SourceGroup,
    tier: string | undefined,
    keys: { provider: KeyProvider; plans: string[] | null }[] | undefined,
    onConnect: ((provider: KeyProvider) => void) | undefined,
): PickerGroup {
    const source = group.source
    if (source === 'paperstack') {
        return {
            key: source,
            title: SOURCE_TITLE[source],
            note: SOURCE_NOTE[source],
            options: group.models.map((m) => ({
                value: m.id,
                primary: m.label ?? m.id,
                badge: creditBadgeLabel(m.credit_multiplier),
                disabled: m.paid_only && tier !== 'paid' ? 'Paid plan' : null,
            })),
        }
    }
    const keyProvider = KEY_FOR[source] as KeyProvider
    const keyStored = keys?.some((k) => k.provider === keyProvider) ?? false
    return {
        key: source,
        title: SOURCE_TITLE[source],
        note: SOURCE_NOTE[source],
        error: group.connected ? group.error : null,
        allowCustom: group.connected,
        monoCustom: true,
        options: group.connected
            ? group.models.map((m) => ({
                  value: m.id,
                  primary: m.id,
                  mono: true,
                  secondary: displayName(source, m.label),
                  badge: m.deprecated ? 'Retiring' : null,
                  badgeTone: 'caution' as const,
                  disabled: m.unsupported ? 'Doesn’t work here yet' : null,
              }))
            : [],
        empty: group.connected
            ? undefined
            : (close) => (
                  <button
                      type="button"
                      onClick={() => {
                          close()
                          onConnect?.(keyProvider)
                      }}
                      className="w-full px-3 py-1.5 text-left text-xs text-muted-foreground hover:bg-accent hover:text-accent-foreground"
                  >
                      {keyStored
                          ? MISSING_PLAN[source]
                          : `Connect your ${keyProvider === 'openrouter' ? 'OpenRouter' : 'OpenCode'} key to choose from ${group.model_count} models`}
                  </button>
              ),
    }
}

function Pick({
    pick,
    choice,
    groups,
    sources,
    hasKey,
    onChange,
}: {
    pick: (typeof PICKS)[number]
    choice: ModelChoice | undefined
    groups: PickerGroup[]
    sources: SourceGroup[] | undefined
    hasKey: (provider: KeyProvider) => boolean
    onChange: (choice: ModelChoice | null) => void
}) {
    const base = useId()
    const source = choice?.source ?? 'paperstack'
    const keyProvider = KEY_FOR[source]
    const unsupported =
        choice?.model != null &&
        sources
            ?.find((g) => g.source === source)
            ?.models.some((m) => m.id === choice.model && m.unsupported)

    return (
        <div className="space-y-1.5">
            <div>
                <label id={`${base}-label`} htmlFor={`${base}-picker`} className="text-sm font-medium">
                    {pick.label}
                </label>
                <p className="text-xs text-muted-foreground">{pick.hint}</p>
            </div>
            <ModelPicker
                id={`${base}-picker`}
                labelId={`${base}-label`}
                groups={groups}
                value={
                    choice && !(choice.source === 'paperstack' && choice.model === null)
                        ? { group: choice.source, value: choice.model as string }
                        : null
                }
                onChange={(next) =>
                    onChange(next ? { source: next.group as ModelSource, model: next.value } : null)
                }
                none={{ label: 'Paperstack default' }}
            />
            {keyProvider && !hasKey(keyProvider) ? (
                <p className="text-xs text-amber-800 dark:text-amber-300">
                    Your {keyProvider === 'openrouter' ? 'OpenRouter' : 'OpenCode'} key isn’t
                    connected. Connect it again, or pick another model.
                </p>
            ) : unsupported ? (
                <p className="text-xs text-amber-800 dark:text-amber-300">
                    {choice?.model} doesn’t work here yet. Pick another model.
                </p>
            ) : (
                <p className="text-xs text-muted-foreground">{PAID_BY[source]}</p>
            )}
        </div>
    )
}
