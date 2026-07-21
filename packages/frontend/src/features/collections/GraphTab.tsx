import { Loader2, RefreshCw } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { ApiError } from '@/api/client';
import {
    useCollectionGraph,
    useBuildCollectionGraph,
    CollectionGraph,
    CollectionGraphResponse,
} from '@/api/collectionGraph';
import CollectionGraphCanvas from './CollectionGraphCanvas';

function relativeTime(iso: string | null): string {
    if (!iso) return '';
    const then = new Date(iso).getTime();
    const now = Date.now();
    const diff = Math.max(0, now - then);
    const mins = Math.floor(diff / 60_000);
    if (mins < 1) return 'just now';
    if (mins < 60) return `${mins}m ago`;
    const hrs = Math.floor(mins / 60);
    if (hrs < 24) return `${hrs}h ago`;
    const days = Math.floor(hrs / 24);
    return `${days}d ago`;
}

function isFewerThanTwoError(error: unknown): boolean {
    return error instanceof ApiError && error.status === 400;
}

function BuildError({ error }: { error: unknown }) {
    const msg = isFewerThanTwoError(error)
        ? 'Add at least 2 papers to this collection to build a graph.'
        : error instanceof Error
          ? error.message
          : 'Failed to build graph.';
    return <p className="mt-2 text-xs text-destructive">{msg}</p>;
}

function GraphHeader({
    graph,
    onRebuild,
    rebuildPending,
}: {
    graph: CollectionGraphResponse;
    onRebuild: () => void;
    rebuildPending: boolean;
}) {
    return (
        <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-sm text-muted-foreground">
                {graph.generated_at && (
                    <span>Generated {relativeTime(graph.generated_at)}</span>
                )}
                {graph.is_stale && (
                    <Badge
                        variant="outline"
                        className="border-amber-500/40 text-amber-600 bg-amber-500/10"
                    >
                        Outdated — collection changed
                    </Badge>
                )}
            </div>
            <Button
                variant="ghost"
                size="sm"
                className="gap-1.5"
                onClick={onRebuild}
                disabled={rebuildPending}
            >
                {rebuildPending ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                    <RefreshCw className="h-3.5 w-3.5" />
                )}
                Rebuild
            </Button>
        </div>
    );
}

function GraphCaption({ payload }: { payload: CollectionGraph }) {
    const parts: string[] = [];
    if (payload.truncated) {
        parts.push(
            `Showing ${payload.paper_count} of ${payload.total_members} most-recent papers`,
        );
    }
    if (payload.no_embedding_count > 0) {
        const noun =
            payload.no_embedding_count === 1 ? 'paper lacks' : 'papers lack';
        parts.push(
            `${payload.no_embedding_count} ${noun} summaries — shown grey/isolated`,
        );
    }
    if (payload.no_refs_count > 0) {
        parts.push(`${payload.no_refs_count} without citation data`);
    }
    if (parts.length === 0) return null;
    return (
        <p className="text-xs text-muted-foreground">{parts.join(' · ')}</p>
    );
}

/**
 * State machine mirroring `InsightSection` (loading → empty → generating →
 * failed → complete). Default-exported so `CollectionDetailPage` can lazy-load
 * it as its own `graph-vendor` chunk.
 */
export default function GraphTab({ collectionId }: { collectionId: string }) {
    const { data: graph, isLoading } = useCollectionGraph(collectionId);
    const build = useBuildCollectionGraph();
    const handleBuild = () => build.mutate(collectionId);

    if (isLoading) {
        return (
            <div className="mt-4">
                <Skeleton className="h-[520px] w-full" />
            </div>
        );
    }

    if (!graph) {
        return (
            <div className="mt-4 flex flex-col items-center justify-center py-16 text-muted-foreground">
                <p className="mb-1 text-lg font-medium">Knowledge graph</p>
                <p className="mb-4 max-w-md text-center text-sm">
                    Map how the papers in this collection relate — semantic
                    similarity and citation links.
                </p>
                <Button onClick={handleBuild} disabled={build.isPending}>
                    {build.isPending ? (
                        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                    ) : null}
                    Build graph
                </Button>
                {build.isError && <BuildError error={build.error} />}
            </div>
        );
    }

    if (graph.status === 'generating') {
        const count = graph.payload?.paper_count;
        return (
            <div className="mt-4 space-y-2">
                <p className="text-sm text-muted-foreground">
                    Mapping{count ? ` ${count}` : ''} papers…
                </p>
                <Skeleton className="h-[520px] w-full" />
            </div>
        );
    }

    if (graph.status === 'failed') {
        return (
            <div className="mt-4 space-y-2">
                <p className="text-sm text-destructive">
                    {graph.error_message || 'Graph build failed.'}
                </p>
                <Button
                    variant="outline"
                    size="sm"
                    onClick={handleBuild}
                    disabled={build.isPending}
                >
                    Retry
                </Button>
            </div>
        );
    }

    // Complete.
    if (!graph.payload) {
        return (
            <div className="mt-4 flex flex-col items-center justify-center py-16 text-muted-foreground">
                <p className="mb-3">No graph data.</p>
                <Button onClick={handleBuild} disabled={build.isPending}>
                    Rebuild
                </Button>
            </div>
        );
    }

    return (
        <div className="mt-4 space-y-4">
            <GraphHeader
                graph={graph}
                onRebuild={handleBuild}
                rebuildPending={build.isPending}
            />
            {build.isError && <BuildError error={build.error} />}
            <GraphCaption payload={graph.payload} />
            <CollectionGraphCanvas payload={graph.payload} />
        </div>
    );
}
