import { lazy, Suspense, useState } from 'react';
import { useParams, useSearchParams } from 'react-router-dom';
import { useCollectionOverview, useCollections } from '@/api/collections';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Skeleton } from '@/components/ui/skeleton';
import { Badge } from '@/components/ui/badge';
import { DocumentBrowser } from '@/features/library/DocumentBrowser';
import { AddPdfModal } from '@/features/library/AddPdfModal';
import { CollectionHeader } from './CollectionHeader';
import { ComparisonMatrix } from './ComparisonMatrix';
import { InsightsTab } from './InsightsTab';
import { CollectionTimeline } from './CollectionTimeline';
import { DuplicatesBanner } from './DuplicatesBanner';
import { DiscoverTab } from './DiscoverTab';

const GraphTab = lazy(() => import('./GraphTab'));

const TAB_VALUES = [
    'papers',
    'overview',
    'compare',
    'timeline',
    'graph',
    'insights',
    'discover',
];

/** Shown in place of the tabs that cannot render without the overview payload. */
function OverviewError() {
    return (
        <div className="flex items-center justify-center py-16">
            <p className="text-destructive">Failed to load collection overview.</p>
        </div>
    );
}

/**
 * A collection as a place: its papers and its six analysis lenses, side by side.
 *
 * Before this, the papers lived on `/library/collection/:id` and everything else
 * on a separate `/overview` route reachable only from a hover-only sidebar menu.
 */
export function CollectionWorkspace() {
    const { collectionId } = useParams<{ collectionId: string }>();
    const { data: overview, isLoading, isError } = useCollectionOverview(collectionId ?? null);
    const { data: allCollections = [] } = useCollections();
    const collection = allCollections.find((c) => c.id === collectionId);

    const [addPdfOpen, setAddPdfOpen] = useState(false);

    // Tab state lives in the URL so every lens is deep-linkable and
    // refresh-stable (?tab=graph).
    const [searchParams, setSearchParams] = useSearchParams();
    const tabParam = searchParams.get('tab');
    const activeTab = tabParam && TAB_VALUES.includes(tabParam) ? tabParam : 'papers';
    const setActiveTab = (value: string) => {
        setSearchParams(
            (prev) => {
                const next = new URLSearchParams(prev);
                next.set('tab', value);
                return next;
            },
            { replace: true },
        );
    };

    // Add PDF is offered from every tab, so send the user to Papers first —
    // otherwise the paper they just added lands somewhere they cannot see it.
    const handleAddPdf = () => {
        setActiveTab('papers');
        setAddPdfOpen(true);
    };

    return (
        <div className="flex-1 overflow-auto bg-background/50 h-full">
            <div className="container mx-auto p-4 md:p-8 max-w-7xl">
                <CollectionHeader
                    collectionId={collectionId!}
                    name={collection?.name}
                    paperCount={overview?.paper_count}
                    indexedCount={overview?.indexed_count}
                    isLoading={isLoading}
                    onAddPdf={handleAddPdf}
                />

                <Tabs value={activeTab} onValueChange={setActiveTab}>
                    <TabsList className="max-w-full justify-start overflow-x-auto">
                        <TabsTrigger value="papers">Papers</TabsTrigger>
                        <TabsTrigger value="overview">Overview</TabsTrigger>
                        <TabsTrigger value="compare">Compare</TabsTrigger>
                        <TabsTrigger value="timeline">Timeline</TabsTrigger>
                        <TabsTrigger value="graph">Graph</TabsTrigger>
                        <TabsTrigger value="insights">Insights</TabsTrigger>
                        <TabsTrigger value="discover">Discover</TabsTrigger>
                    </TabsList>

                    <TabsContent value="papers" className="mt-4">
                        <DocumentBrowser collectionId={collectionId!} onAddPdf={handleAddPdf} />
                    </TabsContent>

                    <TabsContent value="overview">
                        {isError ? (
                            <OverviewError />
                        ) : isLoading ? (
                            <div className="space-y-4 mt-4">
                                <Skeleton className="h-8 w-48" />
                                <Skeleton className="h-32 w-full" />
                                <Skeleton className="h-32 w-full" />
                            </div>
                        ) : overview ? (
                            <div className="space-y-6 mt-4">
                                <DuplicatesBanner collectionId={collectionId!} />
                                <div className="grid grid-cols-2 gap-4">
                                    <div className="rounded-lg border bg-card p-4">
                                        <p className="text-sm text-muted-foreground">Papers</p>
                                        <p className="text-3xl font-bold">{overview.paper_count}</p>
                                    </div>
                                    <div className="rounded-lg border bg-card p-4">
                                        <p className="text-sm text-muted-foreground">Indexed</p>
                                        <p className="text-3xl font-bold">{overview.indexed_count}</p>
                                    </div>
                                </div>

                                {Object.keys(overview.year_distribution).length > 0 && (
                                    <div>
                                        <h3 className="font-semibold mb-3">Year Distribution</h3>
                                        <div className="space-y-2">
                                            {Object.entries(overview.year_distribution).map(([year, count]) => {
                                                const maxCount = Math.max(
                                                    ...Object.values(overview.year_distribution),
                                                );
                                                const pct = maxCount > 0 ? (count / maxCount) * 100 : 0;
                                                return (
                                                    <div key={year} className="flex items-center gap-3">
                                                        <span className="text-sm w-12 text-right text-muted-foreground">
                                                            {year}
                                                        </span>
                                                        <div className="flex-1 h-6 bg-muted rounded overflow-hidden">
                                                            <div
                                                                className="h-full bg-primary/60 rounded"
                                                                style={{ width: `${pct}%` }}
                                                            />
                                                        </div>
                                                        <span className="text-sm w-8 text-muted-foreground">
                                                            {count}
                                                        </span>
                                                    </div>
                                                );
                                            })}
                                        </div>
                                    </div>
                                )}

                                {overview.top_authors.length > 0 && (
                                    <div>
                                        <h3 className="font-semibold mb-3">Top Authors</h3>
                                        <div className="flex flex-wrap gap-2">
                                            {overview.top_authors.map((a) => (
                                                <Badge key={a.name} variant="secondary">
                                                    {a.name}
                                                    <span className="ml-1.5 text-muted-foreground">
                                                        {a.count}
                                                    </span>
                                                </Badge>
                                            ))}
                                        </div>
                                    </div>
                                )}

                                {overview.recent_papers.length > 0 && (
                                    <div>
                                        <h3 className="font-semibold mb-3">Recently Added</h3>
                                        <ul className="space-y-1">
                                            {overview.recent_papers.map((p) => (
                                                <li key={p.id} className="text-sm text-muted-foreground">
                                                    {p.title}
                                                </li>
                                            ))}
                                        </ul>
                                    </div>
                                )}
                            </div>
                        ) : null}
                    </TabsContent>

                    <TabsContent value="compare">
                        <ComparisonMatrix collectionId={collectionId!} />
                    </TabsContent>

                    <TabsContent value="timeline">
                        {isError ? (
                            <OverviewError />
                        ) : isLoading || !overview ? (
                            <div className="space-y-4 mt-4">
                                <Skeleton className="h-8 w-48" />
                                <Skeleton className="h-32 w-full" />
                            </div>
                        ) : (
                            <CollectionTimeline papers={overview.papers} />
                        )}
                    </TabsContent>

                    <TabsContent value="graph">
                        <Suspense
                            fallback={<Skeleton className="h-[520px] w-full mt-4" />}
                        >
                            <GraphTab collectionId={collectionId!} />
                        </Suspense>
                    </TabsContent>

                    <TabsContent value="insights">
                        <InsightsTab
                            collectionId={collectionId!}
                            onGoToCompare={() => setActiveTab('compare')}
                        />
                    </TabsContent>

                    <TabsContent value="discover">
                        <DiscoverTab collectionId={collectionId!} />
                    </TabsContent>
                </Tabs>
            </div>

            {/*
              * Keyed on the collection so the picker's seeded state is rebuilt
              * when the user moves between collections — the route params change
              * without remounting this page.
              */}
            <AddPdfModal
                key={collectionId}
                open={addPdfOpen}
                onOpenChange={setAddPdfOpen}
                defaultCollectionIds={collectionId ? [collectionId] : undefined}
            />
        </div>
    );
}
