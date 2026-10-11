import { useId, useMemo, useState } from 'react';
import { Check, ChevronsUpDown } from 'lucide-react';
import type { ModelProvider, UpstreamModel } from '@/api/admin';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { cn } from '@/lib/utils';
import { PAID_FROM, PROVIDER_NAME, type PickedModel, type PickerGroup } from '../upstreamModels';
import { Chip, Mono } from './AdminPrimitives';

/** Past this many matches a group asks for a narrower search instead of rendering 400 rows. */
const MAX_SHOWN_PER_GROUP = 80;

type Option =
    | { kind: 'none'; key: string }
    | { kind: 'model'; key: string; provider: ModelProvider; model: UpstreamModel }
    | { kind: 'custom'; key: string; provider: ModelProvider; id: string };

/**
 * Picks a model from what the providers list, grouped by who serves it.
 *
 * With more than one group, the group *is* the provider: choosing a Claude
 * model on an OpenCode row is how the row moves to Claude. One choice sets
 * both, so there is no state where the provider and the id disagree.
 *
 * Typing filters, and an id no list has can still be used: provider lists
 * lag new releases, and a provider that can't be reached must not lock the
 * console.
 */
export function UpstreamPicker({
    id,
    labelId,
    groups,
    value,
    onChange,
    none,
    placeholder = 'Pick a model',
}: {
    id: string;
    /** The visible label's id; the trigger is named by it. */
    labelId: string;
    groups: PickerGroup[];
    value: PickedModel | null;
    onChange: (next: PickedModel | null) => void;
    /** An option meaning "no model of its own", e.g. the global fallback. */
    none?: { label: string; detail?: string };
    placeholder?: string;
}) {
    const [open, setOpen] = useState(false);
    const [query, setQuery] = useState('');
    const [active, setActive] = useState(0);
    const listId = useId();
    const optionId = (key: string) => `${listId}-${key.replace(/[^\w-]/g, '_')}`;
    const grouped = groups.length > 1;

    const { options, sections } = useMemo(() => {
        const q = query.trim().toLowerCase();
        const flat: Option[] = [];
        if (none && (!q || none.label.toLowerCase().includes(q))) {
            flat.push({ kind: 'none', key: 'none' });
        }
        const sections = groups.map((group) => {
            const matches = group.models.filter(
                (m) =>
                    !q || m.id.toLowerCase().includes(q) || m.name?.toLowerCase().includes(q),
            );
            const shown = matches.slice(0, MAX_SHOWN_PER_GROUP);
            const first = flat.length;
            for (const model of shown) {
                flat.push({
                    kind: 'model',
                    key: `${group.provider}:${model.id}`,
                    provider: group.provider,
                    model,
                });
            }
            return { group, first, count: shown.length, hidden: matches.length - shown.length };
        });
        const typed = query.trim();
        if (typed) {
            for (const group of groups) {
                if (!group.models.some((m) => m.id === typed)) {
                    flat.push({
                        kind: 'custom',
                        key: `custom:${group.provider}`,
                        provider: group.provider,
                        id: typed,
                    });
                }
            }
        }
        return { options: flat, sections };
    }, [groups, none, query]);

    const activeKey = options[active]?.key;

    function isSelected(option: Option): boolean {
        if (option.kind === 'none') return value === null;
        if (option.kind === 'custom' || !value) return false;
        return option.provider === value.provider && option.model.id === value.id;
    }

    function choose(option: Option) {
        if (option.kind === 'none') onChange(null);
        else if (option.kind === 'model') onChange({ provider: option.provider, id: option.model.id });
        else onChange({ provider: option.provider, id: option.id });
        openWith(false);
    }

    function openWith(next: boolean) {
        setOpen(next);
        if (next) {
            // The query is cleared on every close, so these are unfiltered.
            const selected = options.findIndex(isSelected);
            setActive(selected >= 0 ? selected : 0);
        } else {
            setQuery('');
        }
    }

    const selectedModel =
        value &&
        groups
            .find((g) => g.provider === value.provider)
            ?.models.find((m) => m.id === value.id);

    function renderOption(option: Option, index: number) {
        const selected = isSelected(option);
        return (
            <div
                key={option.key}
                id={optionId(option.key)}
                // A ref rather than an effect: the list is portalled and mounts
                // after the open state flips, so an effect would find nothing.
                ref={
                    index === active
                        ? (el) => el?.scrollIntoView?.({ block: 'nearest' })
                        : undefined
                }
                role="option"
                aria-selected={selected}
                onMouseMove={() => setActive(index)}
                onClick={() => choose(option)}
                className={cn(
                    'flex cursor-pointer items-center gap-2 px-3 py-1.5 text-sm',
                    index === active && 'bg-accent text-accent-foreground',
                )}
            >
                <Check
                    className={cn('h-3.5 w-3.5 shrink-0', selected ? 'opacity-100' : 'opacity-0')}
                    aria-hidden="true"
                />
                {option.kind === 'none' && (
                    <>
                        <span>{none?.label}</span>
                        {none?.detail && (
                            <Mono className="ml-auto text-xs text-[hsl(var(--admin-quiet))]">
                                {none.detail}
                            </Mono>
                        )}
                    </>
                )}
                {option.kind === 'model' && (
                    <>
                        <Mono className="max-w-[80%] shrink-0 truncate">{option.model.id}</Mono>
                        {option.model.deprecated && <Chip tone="signal">Retiring</Chip>}
                        {option.model.name && (
                            // The id is what gets sent, so the name gives way first.
                            <span className="ml-auto min-w-0 truncate pl-3 text-xs text-[hsl(var(--admin-quiet))]">
                                {option.model.name}
                            </span>
                        )}
                    </>
                )}
                {option.kind === 'custom' && (
                    <span className="truncate">
                        Use <Mono>{option.id}</Mono>
                        {grouped && ` on ${PROVIDER_NAME[option.provider]}`}
                    </span>
                )}
            </div>
        );
    }

    return (
        // Modal so it takes its own scroll lock. Opened from the edit panel,
        // which is a modal dialog: the panel's lock blocks wheel and touch
        // scrolling outside itself, and this list is portalled outside it.
        <Popover modal open={open} onOpenChange={openWith}>
            <PopoverTrigger asChild>
                <button
                    id={id}
                    type="button"
                    role="combobox"
                    aria-expanded={open}
                    aria-controls={listId}
                    aria-haspopup="listbox"
                    aria-labelledby={labelId}
                    className="flex h-9 w-full items-center gap-2 rounded-md border border-input bg-background px-3 text-left text-sm shadow-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                >
                    {value ? (
                        <>
                            {grouped && (
                                <span className="shrink-0 text-xs font-medium">
                                    {PROVIDER_NAME[value.provider]}
                                </span>
                            )}
                            <Mono className="truncate">{value.id}</Mono>
                            {selectedModel?.name && (
                                <span className="hidden truncate text-xs text-[hsl(var(--admin-quiet))] sm:inline">
                                    {selectedModel.name}
                                </span>
                            )}
                        </>
                    ) : none ? (
                        <>
                            <span>{none.label}</span>
                            {none.detail && (
                                <Mono className="truncate text-xs text-[hsl(var(--admin-quiet))]">
                                    {none.detail}
                                </Mono>
                            )}
                        </>
                    ) : (
                        <span className="text-muted-foreground">{placeholder}</span>
                    )}
                    <ChevronsUpDown
                        className="ml-auto h-3.5 w-3.5 shrink-0 opacity-50"
                        aria-hidden="true"
                    />
                </button>
            </PopoverTrigger>
            <PopoverContent
                align="start"
                // Portalled outside the console's root, so it carries the
                // admin tokens itself.
                className="admin-scope w-[var(--radix-popover-trigger-width)] min-w-[20rem] p-0"
            >
                <input
                    type="search"
                    aria-label="Search models"
                    aria-controls={listId}
                    aria-activedescendant={activeKey ? optionId(activeKey) : undefined}
                    autoComplete="off"
                    spellCheck={false}
                    value={query}
                    placeholder={grouped ? 'Search, or type any id' : 'Search, or type an id'}
                    onChange={(e) => {
                        setQuery(e.target.value);
                        setActive(0);
                    }}
                    onKeyDown={(e) => {
                        if (e.key === 'ArrowDown') {
                            e.preventDefault();
                            setActive((i) => Math.min(i + 1, options.length - 1));
                        } else if (e.key === 'ArrowUp') {
                            e.preventDefault();
                            setActive((i) => Math.max(i - 1, 0));
                        } else if (e.key === 'Enter') {
                            e.preventDefault();
                            const option = options[active];
                            if (option) choose(option);
                        }
                    }}
                    className="admin-mono w-full border-b border-[hsl(var(--admin-rule))] bg-transparent px-3 py-2.5 text-[0.8125rem] outline-none placeholder:font-sans placeholder:text-muted-foreground"
                />
                <div id={listId} role="listbox" className="max-h-72 overflow-y-auto py-1">
                    {options[0]?.kind === 'none' && renderOption(options[0], 0)}
                    {sections
                        // While searching, a group with nothing to show says nothing.
                        .filter(
                            ({ group, count }) =>
                                !query.trim() || count > 0 || group.loading || group.error,
                        )
                        .map(({ group, first, count, hidden }) => (
                            <div
                                key={group.provider}
                                role="group"
                                aria-label={PROVIDER_NAME[group.provider]}
                            >
                                {grouped && (
                                    <div className="flex items-baseline gap-2 px-3 pb-1 pt-2.5">
                                        <span className="text-xs font-semibold">
                                            {PROVIDER_NAME[group.provider]}
                                        </span>
                                        <span className="text-xs text-[hsl(var(--admin-quiet))]">
                                            {PAID_FROM[group.provider]}
                                        </span>
                                    </div>
                                )}
                                {group.loading && (
                                    <p className="px-3 py-1.5 text-xs text-[hsl(var(--admin-quiet))]">
                                        Loading {PROVIDER_NAME[group.provider]}’s models…
                                    </p>
                                )}
                                {group.error && (
                                    <p className="px-3 py-1.5 text-xs text-[hsl(var(--admin-quiet))]">
                                        {group.error} Type an id to use it anyway.
                                    </p>
                                )}
                                {options
                                    .slice(first, first + count)
                                    .map((option, i) => renderOption(option, first + i))}
                                {hidden > 0 && (
                                    <p className="px-3 py-1.5 text-xs text-[hsl(var(--admin-quiet))]">
                                        {hidden} more. Keep typing to narrow it down.
                                    </p>
                                )}
                            </div>
                        ))}
                    {options.some((o) => o.kind === 'custom') && (
                        // Set apart from the groups: these are not in anyone's list.
                        <div className="mt-1 border-t border-[hsl(var(--admin-rule))] pt-1">
                            {options.map((option, index) =>
                                option.kind === 'custom' ? renderOption(option, index) : null,
                            )}
                        </div>
                    )}
                    {options.length === 0 && !groups.some((g) => g.loading || g.error) && (
                        <p className="px-3 py-3 text-xs text-[hsl(var(--admin-quiet))]">
                            Nothing matches. Type an id to use it.
                        </p>
                    )}
                </div>
            </PopoverContent>
        </Popover>
    );
}
