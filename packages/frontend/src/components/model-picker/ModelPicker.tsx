import { useId, useMemo, useState, type ReactNode } from 'react';
import { Check, ChevronsUpDown } from 'lucide-react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { cn } from '@/lib/utils';

/** Past this many matches a group asks for a narrower search instead of rendering 400 rows. */
const MAX_SHOWN_PER_GROUP = 80;

export interface PickerOption {
    /** What gets saved: a catalog id or a provider's own model id. */
    value: string;
    /** The main text: a model's name, or its id where the id is what people compare. */
    primary: string;
    /** Quiet text on the right, e.g. the provider's display name. */
    secondary?: string | null;
    /** Set the primary text in mono: for ids, which differ by a character or two. */
    mono?: boolean;
    /** A short pill after the primary text, e.g. "2× credits" or "Retiring". */
    badge?: string | null;
    badgeTone?: 'plain' | 'caution';
    /** Why it can't be picked. Set means disabled; the reason replaces `secondary`. */
    disabled?: string | null;
}

export interface PickerGroup {
    /** Unique per picker: the group a picked value belongs to. */
    key: string;
    title: string;
    /** Who pays, or where the list comes from, in a few words. */
    note?: string;
    options: PickerOption[];
    loading?: boolean;
    error?: string | null;
    /** Shown instead of options when there are none, e.g. "connect a key". */
    empty?: (close: () => void) => ReactNode;
    /** Offer a typed id that no option has: provider lists lag new releases. */
    allowCustom?: boolean;
    /** Set typed ids in mono, like this group's options. */
    monoCustom?: boolean;
}

export interface PickerValue {
    group: string;
    value: string;
}

type Row =
    | { kind: 'none'; key: string }
    | { kind: 'option'; key: string; group: PickerGroup; option: PickerOption }
    | { kind: 'custom'; key: string; group: PickerGroup; value: string };

/**
 * A searchable model picker, grouped by where the models come from.
 *
 * With more than one group the group is part of the choice: in the admin
 * console it's the provider (picking a Claude model is the move to Claude);
 * in settings it's who pays (Paperstack credits, or one of your own keys).
 * One choice sets both, so the group and the model can never disagree.
 *
 * Typing filters. Where a group allows it, an id no list has can still be
 * used: lists lag releases, and a list that can't be fetched mustn't lock
 * anyone out.
 *
 * The popover is modal so it takes its own scroll lock: opened from inside a
 * modal dialog, the dialog's lock would otherwise block wheel and touch
 * scrolling here, since this list is portalled outside it.
 */
export function ModelPicker({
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
    value: PickerValue | null;
    onChange: (next: PickerValue | null) => void;
    /** An option meaning "no model of its own", e.g. a default or fallback. */
    none?: { label: string; detail?: string };
    placeholder?: string;
}) {
    const [open, setOpen] = useState(false);
    const [query, setQuery] = useState('');
    const [active, setActive] = useState(0);
    const listId = useId();
    const rowId = (key: string) => `${listId}-${key.replace(/[^\w-]/g, '_')}`;
    const grouped = groups.length > 1;

    const { rows, sections } = useMemo(() => {
        const q = query.trim().toLowerCase();
        const flat: Row[] = [];
        if (none && (!q || none.label.toLowerCase().includes(q))) {
            flat.push({ kind: 'none', key: 'none' });
        }
        const sections = groups.map((group) => {
            const matches = group.options.filter(
                (o) =>
                    !q ||
                    o.value.toLowerCase().includes(q) ||
                    o.primary.toLowerCase().includes(q) ||
                    o.secondary?.toLowerCase().includes(q),
            );
            // What you typed, exactly, before everything that merely contains
            // it: "deepseek-v4-flash" should not sit under its -vision-exp.
            if (q) matches.sort((a, b) => rank(a, q) - rank(b, q));
            const shown = matches.slice(0, MAX_SHOWN_PER_GROUP);
            const first = flat.length;
            for (const option of shown) {
                flat.push({ kind: 'option', key: `${group.key}:${option.value}`, group, option });
            }
            return { group, first, count: shown.length, hidden: matches.length - shown.length };
        });
        const typed = query.trim();
        if (typed) {
            for (const group of groups) {
                if (group.allowCustom && !group.options.some((o) => o.value === typed)) {
                    flat.push({ kind: 'custom', key: `custom:${group.key}`, group, value: typed });
                }
            }
        }
        return { rows: flat, sections };
    }, [groups, none, query]);

    const activeKey = rows[active]?.key;

    function isSelected(row: Row): boolean {
        if (row.kind === 'none') return value === null;
        if (row.kind === 'custom' || !value) return false;
        return row.group.key === value.group && row.option.value === value.value;
    }

    function choose(row: Row) {
        if (row.kind === 'option' && row.option.disabled) return;
        if (row.kind === 'none') onChange(null);
        else if (row.kind === 'option') onChange({ group: row.group.key, value: row.option.value });
        else onChange({ group: row.group.key, value: row.value });
        openWith(false);
    }

    function openWith(next: boolean) {
        setOpen(next);
        if (next) {
            // The query is cleared on every close, so these rows are unfiltered.
            const selected = rows.findIndex(isSelected);
            setActive(selected >= 0 ? selected : 0);
        } else {
            setQuery('');
        }
    }

    const selectedGroup = value ? groups.find((g) => g.key === value.group) : undefined;
    const selectedOption = value
        ? selectedGroup?.options.find((o) => o.value === value.value)
        : undefined;

    function renderRow(row: Row, index: number) {
        const selected = isSelected(row);
        const disabled = row.kind === 'option' ? row.option.disabled : null;
        return (
            <div
                key={row.key}
                id={rowId(row.key)}
                // A ref rather than an effect: the list is portalled and mounts
                // after the open state flips, so an effect would find nothing.
                ref={index === active ? (el) => el?.scrollIntoView?.({ block: 'nearest' }) : undefined}
                role="option"
                aria-selected={selected}
                aria-disabled={disabled ? true : undefined}
                onMouseMove={() => setActive(index)}
                onClick={() => choose(row)}
                className={cn(
                    'flex items-center gap-2 px-3 py-1.5 text-sm',
                    disabled ? 'cursor-not-allowed opacity-60' : 'cursor-pointer',
                    index === active && 'bg-accent text-accent-foreground',
                )}
            >
                <Check
                    className={cn('h-3.5 w-3.5 shrink-0', selected ? 'opacity-100' : 'opacity-0')}
                    aria-hidden="true"
                />
                {row.kind === 'none' && (
                    <>
                        <span>{none?.label}</span>
                        {none?.detail && (
                            <span className="admin-mono ml-auto text-xs text-muted-foreground">
                                {none.detail}
                            </span>
                        )}
                    </>
                )}
                {row.kind === 'option' && (
                    <>
                        <span
                            className={cn(
                                'max-w-[80%] shrink-0 truncate',
                                row.option.mono && 'admin-mono text-[0.8125rem]',
                            )}
                        >
                            {row.option.primary}
                        </span>
                        {row.option.badge && (
                            <Badge tone={row.option.badgeTone}>{row.option.badge}</Badge>
                        )}
                        {(disabled || row.option.secondary) && (
                            // The primary text is what gets compared, so this gives way first.
                            <span className="ml-auto min-w-0 truncate pl-3 text-xs text-muted-foreground">
                                {disabled || row.option.secondary}
                            </span>
                        )}
                    </>
                )}
                {row.kind === 'custom' && (
                    <span className="truncate">
                        Use{' '}
                        <span className={cn(row.group.monoCustom && 'admin-mono text-[0.8125rem]')}>
                            {row.value}
                        </span>
                        {grouped && ` on ${row.group.title}`}
                    </span>
                )}
            </div>
        );
    }

    const monoValue = selectedOption ? selectedOption.mono : selectedGroup?.monoCustom;

    return (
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
                    // Inline-size containment: the trigger takes the width it's
                    // given and never reports a long model id as its minimum,
                    // which would otherwise widen a grid layout (like a dialog)
                    // past its edge instead of truncating the id.
                    className="flex h-9 w-full items-center gap-2 rounded-md border border-input bg-background px-3 text-left text-sm shadow-sm [contain:inline-size] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                >
                    {value ? (
                        <>
                            {grouped && (
                                <span className="shrink-0 text-xs font-medium">
                                    {selectedGroup?.title ?? value.group}
                                </span>
                            )}
                            {/* min-w-0 lets these shrink: a long id must truncate,
                                never widen the dialog it sits in. */}
                            <span
                                className={cn(
                                    'min-w-0 truncate',
                                    monoValue && 'admin-mono text-[0.8125rem]',
                                )}
                            >
                                {selectedOption?.primary ?? value.value}
                            </span>
                            {selectedOption?.secondary && (
                                <span className="hidden min-w-0 shrink-[2] truncate text-xs text-muted-foreground sm:inline">
                                    {selectedOption.secondary}
                                </span>
                            )}
                            {selectedOption?.badge && (
                                <Badge tone={selectedOption.badgeTone}>{selectedOption.badge}</Badge>
                            )}
                        </>
                    ) : none ? (
                        <>
                            <span className="min-w-0 truncate">{none.label}</span>
                            {none.detail && (
                                <span className="admin-mono min-w-0 truncate text-xs text-muted-foreground">
                                    {none.detail}
                                </span>
                            )}
                        </>
                    ) : (
                        <span className="text-muted-foreground">{placeholder}</span>
                    )}
                    <ChevronsUpDown className="ml-auto h-3.5 w-3.5 shrink-0 opacity-50" aria-hidden="true" />
                </button>
            </PopoverTrigger>
            <PopoverContent
                align="start"
                className="w-[var(--radix-popover-trigger-width)] min-w-[min(20rem,calc(100vw-2rem))] p-0"
            >
                <input
                    type="search"
                    aria-label="Search models"
                    aria-controls={listId}
                    aria-activedescendant={activeKey ? rowId(activeKey) : undefined}
                    autoComplete="off"
                    spellCheck={false}
                    value={query}
                    placeholder={
                        groups.some((g) => g.allowCustom)
                            ? grouped
                                ? 'Search, or type any id'
                                : 'Search, or type an id'
                            : 'Search models'
                    }
                    onChange={(e) => {
                        setQuery(e.target.value);
                        setActive(0);
                    }}
                    onKeyDown={(e) => {
                        if (e.key === 'ArrowDown') {
                            e.preventDefault();
                            setActive((i) => Math.min(i + 1, rows.length - 1));
                        } else if (e.key === 'ArrowUp') {
                            e.preventDefault();
                            setActive((i) => Math.max(i - 1, 0));
                        } else if (e.key === 'Enter') {
                            e.preventDefault();
                            const row = rows[active];
                            if (row) choose(row);
                        }
                    }}
                    className="admin-mono w-full border-b border-border bg-transparent px-3 py-2.5 text-[0.8125rem] outline-none placeholder:font-sans placeholder:text-muted-foreground"
                />
                <div id={listId} role="listbox" className="max-h-72 overflow-y-auto py-1">
                    {rows[0]?.kind === 'none' && renderRow(rows[0], 0)}
                    {sections
                        // While searching, a group with nothing to show says nothing.
                        .filter(
                            ({ group, count }) =>
                                !query.trim() || count > 0 || group.loading || group.error,
                        )
                        .map(({ group, first, count, hidden }) => (
                            <div key={group.key} role="group" aria-label={group.title}>
                                {grouped && (
                                    <div className="flex items-baseline gap-2 px-3 pb-1 pt-2.5">
                                        <span className="text-xs font-semibold">{group.title}</span>
                                        {group.note && (
                                            <span className="text-xs text-muted-foreground">
                                                {group.note}
                                            </span>
                                        )}
                                    </div>
                                )}
                                {group.loading && (
                                    <p className="px-3 py-1.5 text-xs text-muted-foreground">
                                        Loading {group.title}’s models…
                                    </p>
                                )}
                                {group.error && (
                                    <p className="px-3 py-1.5 text-xs text-muted-foreground">
                                        {group.error}
                                        {group.allowCustom && ' Type an id to use it anyway.'}
                                    </p>
                                )}
                                {!group.loading &&
                                    group.options.length === 0 &&
                                    group.empty?.(() => openWith(false))}
                                {rows
                                    .slice(first, first + count)
                                    .map((row, i) => renderRow(row, first + i))}
                                {hidden > 0 && (
                                    <p className="px-3 py-1.5 text-xs text-muted-foreground">
                                        {hidden} more. Keep typing to narrow it down.
                                    </p>
                                )}
                            </div>
                        ))}
                    {rows.some((r) => r.kind === 'custom') && (
                        // Set apart from the groups: these are not in anyone's list.
                        <div className="mt-1 border-t border-border pt-1">
                            {rows.map((row, index) => (row.kind === 'custom' ? renderRow(row, index) : null))}
                        </div>
                    )}
                    {rows.length === 0 && query.trim() && !groups.some((g) => g.loading || g.error) && (
                        <p className="px-3 py-3 text-xs text-muted-foreground">
                            {groups.some((g) => g.allowCustom)
                                ? 'Nothing matches. Type an id to use it.'
                                : 'Nothing matches.'}
                        </p>
                    )}
                </div>
            </PopoverContent>
        </Popover>
    );
}

/** 0: the id is what was typed; 1: it starts with it; 2: it only contains it. */
function rank(option: PickerOption, q: string): number {
    const value = option.value.toLowerCase();
    const bare = value.slice(value.lastIndexOf('/') + 1);
    if (value === q || bare === q) return 0;
    if (value.startsWith(q) || bare.startsWith(q)) return 1;
    return 2;
}

function Badge({ children, tone = 'plain' }: { children: ReactNode; tone?: 'plain' | 'caution' }) {
    return (
        <span
            className={cn(
                'inline-flex shrink-0 items-center whitespace-nowrap rounded px-1.5 py-0.5 text-[10px] font-medium leading-none',
                tone === 'plain' && 'bg-secondary text-secondary-foreground',
                tone === 'caution' &&
                    'border border-amber-500/40 bg-amber-500/10 text-amber-800 dark:text-amber-300',
            )}
        >
            {children}
        </span>
    );
}
