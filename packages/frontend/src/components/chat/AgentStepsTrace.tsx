/**
 * Activity trace for agent-mode assistant replies.
 *
 * Collapsed: one verb-first line summarizing the run ("Searched ×2 · read
 * pages 3–7"), or the current action while a tool is still running.
 * Expanded: per-step rows pairing each tool_call with its tool_result.
 * Renders nothing when there are no steps (legacy / one-shot messages).
 */

import { useMemo, useState } from 'react';
import { ChevronDown, Loader2 } from 'lucide-react';
import type { AgentStep } from '@/api/chat';

interface AgentStepsTraceProps {
    steps: AgentStep[];
    isStreaming?: boolean;
}

type RowStatus = 'running' | 'ok' | 'error' | 'note';

interface TraceRow {
    key: string;
    tool?: string;
    kind: string;
    verb: string;
    presentVerb: string;
    detail: string | null;
    status: RowStatus;
    durationMs: number | null;
    pages: [number, number] | null;
}

const KNOWN_TOOLS = new Set([
    'search_paper',
    'search_collection',
    'read_pages',
    'get_paper_metadata',
    'list_collection_papers',
]);

/**
 * A 1-based page number, or null. Args come straight from the model, so a
 * rejected call still reaches the trace: `Number(null)` is 0 and passes
 * `Number.isFinite`, which is how a null page_start would render as "page 0"
 * and drag any merged span down with it.
 */
function toPage(raw: unknown): number | null {
    if (raw === null || raw === undefined || typeof raw === 'boolean') return null;
    const n = Number(raw);
    return Number.isFinite(n) && n >= 1 ? n : null;
}

function pageRange(step: AgentStep): [number, number] | null {
    const start = toPage(step.args?.page_start);
    if (start === null) return null;
    const end = toPage(step.args?.page_end) ?? start;
    return [start, Math.max(start, end)];
}

/** Merge overlapping and adjacent ranges; leave disjoint ones apart. */
function mergeRanges(ranges: [number, number][]): [number, number][] {
    const merged: [number, number][] = [];
    for (const [start, end] of [...ranges].sort((a, b) => a[0] - b[0])) {
        const last = merged[merged.length - 1];
        if (last && start <= last[1] + 1) {
            last[1] = Math.max(last[1], end);
        } else {
            merged.push([start, end]);
        }
    }
    return merged;
}

function rangesLabel(ranges: [number, number][]): string {
    if (ranges.length === 0) return 'pages';
    const body = ranges.map(([a, b]) => (a === b ? `${a}` : `${a}–${b}`)).join(', ');
    const singular = ranges.length === 1 && ranges[0][0] === ranges[0][1];
    return `${singular ? 'page' : 'pages'} ${body}`;
}

function pagesLabel(range: [number, number] | null): string {
    return range ? rangesLabel([range]) : 'pages';
}

function toolVerbs(step: AgentStep): { past: string; present: string } {
    switch (step.tool) {
        case 'search_paper':
            return { past: 'Searched this paper', present: 'Searching this paper' };
        case 'search_collection':
            return { past: 'Searched the collection', present: 'Searching the collection' };
        case 'read_pages': {
            const label = pagesLabel(pageRange(step));
            return { past: `Read ${label}`, present: `Reading ${label}` };
        }
        case 'get_paper_metadata':
            return { past: 'Looked up paper details', present: 'Looking up paper details' };
        case 'list_collection_papers':
            return { past: 'Listed collection papers', present: 'Listing collection papers' };
        default:
            return { past: `Ran ${step.tool ?? 'a tool'}`, present: `Running ${step.tool ?? 'a tool'}` };
    }
}

function noteVerb(step: AgentStep): string {
    switch (step.kind) {
        case 'grounding_nudge':
            return 'Nudged to consult sources';
        case 'budget_exhausted':
            return 'Reached step limit';
        case 'intent_gate':
            return 'Off-scope question';
        case 'ungrounded_finalize':
            return 'Answered without consulting sources';
        default:
            return step.kind;
    }
}

function callDetail(step: AgentStep): string | null {
    const query = step.args?.query;
    return typeof query === 'string' && query ? `“${query}”` : null;
}

function coalesceSteps(steps: AgentStep[]): TraceRow[] {
    const rows: TraceRow[] = [];
    const open = new Map<string, TraceRow>();
    steps.forEach((step, i) => {
        if (step.kind === 'tool_call') {
            const verbs = toolVerbs(step);
            const row: TraceRow = {
                key: `${i}`,
                tool: step.tool,
                kind: step.kind,
                verb: verbs.past,
                presentVerb: verbs.present,
                detail: callDetail(step),
                status: 'running',
                durationMs: null,
                pages: step.tool === 'read_pages' ? pageRange(step) : null,
            };
            rows.push(row);
            if (step.tool) open.set(step.tool, row);
            return;
        }
        if (step.kind === 'tool_result') {
            const row = step.tool ? open.get(step.tool) : undefined;
            if (row && row.status === 'running') {
                row.status = step.status === 'error' ? 'error' : 'ok';
                if (step.summary) {
                    row.detail = row.detail ? `${row.detail} — ${step.summary}` : step.summary;
                }
                row.durationMs = step.duration_ms ?? null;
                open.delete(step.tool!);
            } else {
                // Result without a preceding call record (defensive).
                const verbs = toolVerbs(step);
                rows.push({
                    key: `${i}`,
                    tool: step.tool,
                    kind: step.kind,
                    verb: verbs.past,
                    presentVerb: verbs.present,
                    detail: step.summary ?? null,
                    status: step.status === 'error' ? 'error' : 'ok',
                    durationMs: step.duration_ms ?? null,
                    pages: step.tool === 'read_pages' ? pageRange(step) : null,
                });
            }
            return;
        }
        rows.push({
            key: `${i}`,
            kind: step.kind,
            verb: noteVerb(step),
            presentVerb: noteVerb(step),
            detail: step.summary ?? null,
            status: 'note',
            durationMs: null,
            pages: null,
        });
    });
    return rows;
}

function summarize(rows: TraceRow[]): string {
    const frags: string[] = [];
    const searches = rows.filter(
        (r) => r.tool === 'search_paper' || r.tool === 'search_collection',
    );
    if (searches.length > 0) {
        frags.push(searches.length > 1 ? `searched ×${searches.length}` : 'searched');
    }
    const reads = rows.filter((r) => r.tool === 'read_pages');
    if (reads.length > 0) {
        const ranges = reads.map((r) => r.pages).filter((p): p is [number, number] => p !== null);
        // Reading 1–2 and 20–21 is not reading 1–21: a min/max span would
        // claim twenty pages were read on the one line most users ever see.
        frags.push(`read ${rangesLabel(mergeRanges(ranges))}`);
    }
    if (rows.some((r) => r.tool === 'get_paper_metadata')) frags.push('looked up details');
    if (rows.some((r) => r.tool === 'list_collection_papers')) frags.push('listed papers');
    for (const tool of new Set(
        rows.filter((r) => r.tool && !KNOWN_TOOLS.has(r.tool)).map((r) => r.tool!),
    )) {
        frags.push(tool);
    }
    if (rows.some((r) => r.kind === 'intent_gate')) frags.push('off-scope');
    if (rows.some((r) => r.kind === 'ungrounded_finalize')) frags.push('ungrounded');
    if (rows.some((r) => r.kind === 'budget_exhausted')) frags.push('step limit reached');
    const errors = rows.filter((r) => r.status === 'error').length;
    if (errors > 0) frags.push(errors > 1 ? `${errors} calls failed` : '1 call failed');
    if (frags.length === 0) return 'Agent activity';
    const line = frags.join(' · ');
    return line.charAt(0).toUpperCase() + line.slice(1);
}

function formatDuration(ms: number): string {
    return ms < 1000 ? `${ms}ms` : `${(ms / 1000).toFixed(1)}s`;
}

export function AgentStepsTrace({ steps, isStreaming = false }: AgentStepsTraceProps) {
    const [expanded, setExpanded] = useState(false);
    const rows = useMemo(() => coalesceSteps(steps), [steps]);
    if (rows.length === 0) return null;

    const lastRow = rows[rows.length - 1];
    const runningRow = isStreaming && lastRow.status === 'running' ? lastRow : null;

    return (
        <div className="w-full min-w-0" data-testid="agent-steps-trace">
            <button
                type="button"
                onClick={() => setExpanded((v) => !v)}
                aria-expanded={expanded}
                aria-label="Agent activity"
                className="flex items-center gap-1.5 max-w-full text-[11px] leading-4 text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
            >
                {runningRow && <Loader2 className="h-3 w-3 shrink-0 animate-spin" />}
                <span className="truncate">
                    {runningRow ? `${runningRow.presentVerb}…` : summarize(rows)}
                </span>
                <ChevronDown
                    className={`h-3 w-3 shrink-0 transition-transform motion-reduce:transition-none ${expanded ? 'rotate-180' : ''}`}
                />
            </button>
            {expanded && (
                <ol className="mt-1 mb-0.5 ml-0.5 flex flex-col gap-1 border-l border-border pl-2.5">
                    {rows.map((row) => {
                        // A call is only "running" while the stream is live; an
                        // unresolved call on a finished message was cut short,
                        // and must not read as one that completed.
                        const running = row.status === 'running' && isStreaming;
                        const interrupted = row.status === 'running' && !isStreaming;
                        return (
                            <li
                                key={row.key}
                                className="flex items-baseline gap-1.5 min-w-0 text-[11px] leading-4"
                            >
                                <span
                                    className={`shrink-0 ${
                                        row.status === 'error'
                                            ? 'text-destructive'
                                            : row.status === 'note' || interrupted
                                              ? 'text-muted-foreground italic'
                                              : 'text-foreground/80'
                                    }`}
                                >
                                    {running ? `${row.presentVerb}…` : row.verb}
                                </span>
                                {interrupted ? (
                                    <span className="truncate text-muted-foreground/80">
                                        interrupted
                                    </span>
                                ) : (
                                    row.detail && (
                                        <span className="truncate text-muted-foreground/80">
                                            {row.detail}
                                        </span>
                                    )
                                )}
                                {running ? (
                                    <Loader2 className="h-2.5 w-2.5 shrink-0 animate-spin text-muted-foreground/60" />
                                ) : (
                                    row.durationMs !== null && (
                                        <span className="shrink-0 text-[10px] tabular-nums text-muted-foreground/60">
                                            {formatDuration(row.durationMs)}
                                        </span>
                                    )
                                )}
                            </li>
                        );
                    })}
                </ol>
            )}
        </div>
    );
}
