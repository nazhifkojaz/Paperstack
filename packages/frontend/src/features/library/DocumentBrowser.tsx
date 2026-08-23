import { useRef, useState, useEffect, useMemo } from 'react';
import { usePdfs, useDeletePdf, useBulkDeletePdfs, type Pdf } from '@/api/pdfs';
import { useLibraryStore } from '@/stores/libraryStore';
import { useSemanticSearch } from '@/api/chat';
import { useValidateCitations, useBulkExportCitations } from '@/api/citations';
import { EditPdfDialog } from './EditPdfDialog';
import { ManageProjectsDialog } from './ManageProjectsDialog';
import { FilterBar } from './FilterBar';
import { PdfGrid } from './PdfGrid';
import { PdfList } from './PdfList';
import { FloatingActionBar } from './FloatingActionBar';
import { ExportDialog } from './ExportDialog';
import { DeepSearchResults } from './DeepSearchResults';
import { ConfirmDialog } from '@/components/ConfirmDialog';
import { toast } from 'sonner';

interface DocumentBrowserProps {
    /** `null` browses every document; a collection id scopes the browser to it. */
    collectionId: string | null;
    /**
     * Opens the page's Add PDF dialog. The dialog itself is rendered by the
     * page, not here — a collection's header offers it from every tab, and this
     * browser is mounted on only one of them.
     */
    onAddPdf: () => void;
}

/**
 * The document browser: filter bar, grid/list, bulk selection, and every dialog
 * that acts on a PDF.
 *
 * Rendered both by `/library` (All Documents) and by the Papers tab of a
 * collection workspace, so the two surfaces cannot drift apart.
 */
export function DocumentBrowser({ collectionId, onAddPdf }: DocumentBrowserProps) {
    const {
        viewMode,
        searchQuery,
        sortOption,
        isSelectionMode,
        selectedPdfIds,
        clearSelection,
        setSelectionMode,
        isDeepSearch,
        setSelectedProjectId,
    } = useLibraryStore();

    // Queries below read `collectionId` directly rather than the store, so a
    // route change never renders one frame against the previous collection's
    // filter. The store still mirrors it because the sidebar falls back to that
    // value when the route carries no collection of its own.
    useEffect(() => {
        setSelectedProjectId(collectionId);
    }, [collectionId, setSelectedProjectId]);

    const semanticSearch = useSemanticSearch();

    // Debounced semantic search
    useEffect(() => {
        if (!isDeepSearch || !searchQuery.trim()) return;
        const timer = setTimeout(() => {
            semanticSearch.mutate({
                query: searchQuery,
                collection_id: collectionId ?? undefined,
                limit: 20,
            });
        }, 500);
        return () => clearTimeout(timer);
    }, [searchQuery, isDeepSearch, collectionId]); // eslint-disable-line react-hooks/exhaustive-deps

    const { data: pdfs = [], isLoading, isError, error } = usePdfs({
        collection_id: collectionId,
        q: searchQuery || undefined,
        sort: sortOption
    });

    const deletePdf = useDeletePdf();
    const bulkDeletePdfs = useBulkDeletePdfs();
    const validateCitations = useValidateCitations();
    const bulkExportCitations = useBulkExportCitations();

    const prevFilters = useRef({
        collectionId,
        searchQuery,
        sortOption
    });

    // Modal / dialog state
    const [editPdf, setEditPdf] = useState<Pdf | null>(null);
    const [manageProjectsPdf, setManageProjectsPdf] = useState<Pdf | null>(null);

    // Delete confirmation state
    const [deleteConfirmPdf, setDeleteConfirmPdf] = useState<Pdf | null>(null);
    const [deleteBulkConfirm, setDeleteBulkConfirm] = useState(false);

    // Citation export state
    const [showExportDialog, setShowExportDialog] = useState(false);
    const [validationResult, setValidationResult] = useState<{
        hasCitationCount: number;
        missingPdfs: Pdf[];
    } | null>(null);

    // Clear selection when filters change
    useEffect(() => {
        const filters = { collectionId, searchQuery, sortOption };
        const filtersChanged =
            filters.collectionId !== prevFilters.current.collectionId ||
            filters.searchQuery !== prevFilters.current.searchQuery ||
            filters.sortOption !== prevFilters.current.sortOption;

        if (filtersChanged && isSelectionMode) clearSelection();
        prevFilters.current = filters;
    }, [collectionId, searchQuery, sortOption, isSelectionMode, clearSelection]);

    // Delete handlers
    const handleDeleteClick = (id: string) => {
        const pdf = pdfs.find((p) => p.id === id);
        if (pdf) setDeleteConfirmPdf(pdf);
    };

    const handleDeleteConfirm = async () => {
        if (!deleteConfirmPdf) return;

        try {
            await toast.promise(deletePdf.mutateAsync(deleteConfirmPdf.id), {
                loading: 'Deleting PDF...',
                success: 'PDF deleted',
                error: 'Failed to delete PDF',
            });
        } catch {
            // error shown by toast
        } finally {
            setDeleteConfirmPdf(null);
        }
    };

    const handleBulkDeleteClick = () => {
        setDeleteBulkConfirm(true);
    };

    const handleBulkDeleteConfirm = async () => {
        const ids = Array.from(selectedPdfIds);
        if (ids.length === 0) return;

        try {
            await toast.promise(bulkDeletePdfs.mutateAsync(ids), {
                loading: `Deleting ${ids.length} PDF${ids.length > 1 ? 's' : ''}...`,
                success: `${ids.length} PDF${ids.length > 1 ? 's' : ''} deleted`,
                error: 'Failed to delete PDFs',
            });
            clearSelection();
            setSelectionMode(false);
        } catch {
            // error shown by toast
        } finally {
            setDeleteBulkConfirm(false);
        }
    };

    // Citation export
    const selectedPdfs = useMemo(
        () => pdfs.filter((pdf) => selectedPdfIds.has(pdf.id)),
        [pdfs, selectedPdfIds],
    );

    const handleExportClick = async () => {
        const pdfIds = Array.from(selectedPdfIds);
        if (pdfIds.length === 0) return;

        try {
            const result = await validateCitations.mutateAsync(pdfIds);
            const missingPdfs = pdfs.filter(pdf => result.missing.includes(pdf.id));
            const hasCitationCount = result.has_citation.length;

            if (missingPdfs.length === 0) {
                await bulkExportCitations.mutateAsync({ pdf_ids: pdfIds, format: 'bibtex' });
                setSelectionMode(false);
                return;
            }

            setValidationResult({ hasCitationCount, missingPdfs });
            setShowExportDialog(true);
        } catch {
            toast.error('Export failed. Please try again.');
        }
    };

    const handleExportConfirm = async () => {
        if (!validationResult) return;
        const pdfsWithCitations = selectedPdfs
            .filter(pdf => !validationResult.missingPdfs.some(m => m.id === pdf.id))
            .map(pdf => pdf.id);

        try {
            if (pdfsWithCitations.length > 0) {
                await bulkExportCitations.mutateAsync({ pdf_ids: pdfsWithCitations, format: 'bibtex' });
            }
            setShowExportDialog(false);
            setValidationResult(null);
            setSelectionMode(false);
        } catch {
            toast.error('Export failed. Please try again.');
        }
    };

    return (
        <>
            <div className="bg-background rounded-xl border shadow-sm p-4 md:p-6 min-h-[500px]">
                <FilterBar totalCount={pdfs.length} />

                {isError ? (
                    <div className="flex flex-col items-center justify-center p-12 text-center text-destructive">
                        <p className="text-lg font-medium">Error loading PDFs</p>
                        <p className="text-sm mt-1">{(error as Error)?.message || 'Something went wrong.'}</p>
                    </div>
                ) : isDeepSearch && searchQuery.trim() ? (
                    <DeepSearchResults
                        results={semanticSearch.data ?? []}
                        isLoading={semanticSearch.isPending}
                        query={searchQuery}
                    />
                ) : (
                    <div className="mt-4">
                        {viewMode === 'grid' ? (
                            <PdfGrid
                                pdfs={pdfs}
                                isLoading={isLoading}
                                searchQuery={searchQuery}
                                onEdit={setEditPdf}
                                onDelete={handleDeleteClick}
                                onManageProjects={setManageProjectsPdf}
                                onAddPdf={onAddPdf}
                                collectionId={collectionId}
                            />
                        ) : (
                            <PdfList
                                pdfs={pdfs}
                                isLoading={isLoading}
                                searchQuery={searchQuery}
                                onEdit={setEditPdf}
                                onDelete={handleDeleteClick}
                                onManageProjects={setManageProjectsPdf}
                                onAddPdf={onAddPdf}
                                collectionId={collectionId}
                            />
                        )}
                    </div>
                )}
            </div>

            {/* Dialogs */}
            <EditPdfDialog
                key={editPdf?.id ?? 'none'}
                pdf={editPdf}
                open={!!editPdf}
                onOpenChange={(open) => { if (!open) setEditPdf(null); }}
            />

            <ManageProjectsDialog
                pdf={manageProjectsPdf}
                open={!!manageProjectsPdf}
                onOpenChange={(open) => { if (!open) setManageProjectsPdf(null); }}
            />

            {isSelectionMode && (
                <FloatingActionBar
                    selectedCount={selectedPdfIds.size}
                    onExport={handleExportClick}
                    onDelete={handleBulkDeleteClick}
                    onCancel={() => setSelectionMode(false)}
                />
            )}

            {validationResult && (
                <ExportDialog
                    isOpen={showExportDialog}
                    hasCitationCount={validationResult.hasCitationCount}
                    missingPdfs={validationResult.missingPdfs}
                    onConfirm={handleExportConfirm}
                    onCancel={() => {
                        setShowExportDialog(false);
                        setValidationResult(null);
                    }}
                />
            )}

            {/* Delete confirmation dialogs */}
            <ConfirmDialog
                open={!!deleteConfirmPdf}
                title="Delete PDF?"
                description={
                    <span>
                        <strong>&ldquo;{deleteConfirmPdf?.title}&rdquo;</strong> will be permanently deleted.
                        This action cannot be undone.
                    </span>
                }
                confirmLabel="Delete"
                variant="destructive"
                isLoading={deletePdf.isPending}
                onConfirm={handleDeleteConfirm}
                onCancel={() => setDeleteConfirmPdf(null)}
            />

            <ConfirmDialog
                open={deleteBulkConfirm}
                title={`Delete ${selectedPdfIds.size} PDF${selectedPdfIds.size > 1 ? 's' : ''}?`}
                description={
                    <span>
                        {selectedPdfIds.size} PDF{selectedPdfIds.size > 1 ? 's' : ''} will be permanently deleted.
                        This action cannot be undone.
                    </span>
                }
                confirmLabel="Delete All"
                variant="destructive"
                isLoading={bulkDeletePdfs.isPending}
                onConfirm={handleBulkDeleteConfirm}
                onCancel={() => setDeleteBulkConfirm(false)}
            />
        </>
    );
}
