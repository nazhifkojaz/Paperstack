import { useState } from 'react';
import { DocumentBrowser } from './DocumentBrowser';
import { AddPdfModal } from './AddPdfModal';
import { Button } from '@/components/ui/button';
import { Plus } from 'lucide-react';
import { OnboardingTour } from '@/features/onboarding/OnboardingTour';

/**
 * All Documents — the unscoped library.
 *
 * A single collection is not browsed here; it gets its own workspace at
 * `/library/collection/:collectionId`, where this same browser is one tab
 * among the collection's analysis views.
 */
export function LibraryPage() {
    const [addPdfOpen, setAddPdfOpen] = useState(false);

    return (
        <div className="flex-1 overflow-auto bg-background/50 h-full">
            <OnboardingTour />
            <div className="container mx-auto p-4 md:p-8 max-w-7xl">
                <div className="mb-8 flex items-start justify-between">
                    <div>
                        <h1 className="text-3xl font-bold tracking-tight mb-2">My Library</h1>
                        <p className="text-muted-foreground">
                            Manage, organize, and read your PDF documents.
                        </p>
                    </div>
                    <Button onClick={() => setAddPdfOpen(true)} className="gap-2" data-tour="library-add">
                        <Plus className="h-4 w-4" />
                        Add PDF
                    </Button>
                </div>

                <DocumentBrowser collectionId={null} onAddPdf={() => setAddPdfOpen(true)} />
            </div>

            <AddPdfModal open={addPdfOpen} onOpenChange={setAddPdfOpen} />
        </div>
    );
}
