import { Link } from 'react-router-dom';
import { ChevronRight, Download, MessageSquare, Plus } from 'lucide-react';
import { useExportCollection } from '@/api/collections';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuItem,
    DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';

interface CollectionHeaderProps {
    collectionId: string;
    name?: string;
    paperCount?: number;
    indexedCount?: number;
    isLoading: boolean;
    onAddPdf: () => void;
}

/**
 * Identity and collection-wide actions, above the workspace tabs.
 *
 * Export lives here rather than inside the Overview tab so it stays reachable
 * from every view of the collection.
 */
export function CollectionHeader({
    collectionId,
    name,
    paperCount,
    indexedCount,
    isLoading,
    onAddPdf,
}: CollectionHeaderProps) {
    const exportCollection = useExportCollection();

    return (
        <div className="mb-6">
            <nav className="mb-2 flex items-center gap-1 text-sm text-muted-foreground">
                <Link to="/library" className="hover:text-foreground transition-colors">
                    Library
                </Link>
                <ChevronRight className="h-3.5 w-3.5 opacity-50" />
                <span className="truncate text-foreground">{name ?? 'Collection'}</span>
            </nav>

            <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
                <div className="min-w-0">
                    <h1 className="text-2xl font-bold tracking-tight truncate">
                        {name ?? 'Collection'}
                    </h1>
                    {isLoading ? (
                        <Skeleton className="mt-1.5 h-4 w-40" />
                    ) : (
                        <p className="mt-1 text-sm text-muted-foreground">
                            {paperCount ?? 0} {paperCount === 1 ? 'paper' : 'papers'}
                            <span className="mx-1.5 opacity-50">·</span>
                            {indexedCount ?? 0} indexed
                        </p>
                    )}
                </div>

                <div className="flex shrink-0 items-center gap-2">
                    <Button variant="outline" size="sm" className="gap-1.5" asChild>
                        <Link to={`/chat/collection/${collectionId}`}>
                            <MessageSquare className="h-3.5 w-3.5" />
                            Chat
                        </Link>
                    </Button>

                    <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                            <Button
                                variant="outline"
                                size="sm"
                                className="gap-1.5"
                                disabled={exportCollection.isPending}
                            >
                                <Download className="h-3.5 w-3.5" />
                                Export
                            </Button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end">
                            <DropdownMenuItem
                                onClick={() =>
                                    exportCollection.mutate({
                                        id: collectionId,
                                        format: 'bibtex',
                                        name,
                                    })
                                }
                            >
                                Export BibTeX
                            </DropdownMenuItem>
                            <DropdownMenuItem
                                onClick={() =>
                                    exportCollection.mutate({
                                        id: collectionId,
                                        format: 'markdown',
                                        name,
                                    })
                                }
                            >
                                Export Markdown
                            </DropdownMenuItem>
                        </DropdownMenuContent>
                    </DropdownMenu>

                    <Button size="sm" className="gap-1.5" onClick={onAddPdf}>
                        <Plus className="h-3.5 w-3.5" />
                        Add PDF
                    </Button>
                </div>
            </div>
        </div>
    );
}
