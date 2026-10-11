import { useState } from 'react';
import {
    Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle,
} from '@/components/ui/dialog';
import type { KeyProvider } from '@/api/settings';
import { KeyConnections } from '@/features/settings/KeyConnections';
import { ModelChoices } from '@/features/settings/ModelChoices';

interface Props {
    open: boolean;
    onOpenChange: (open: boolean) => void;
}

/**
 * The auto-highlight shortcut to using your own key: connect one, then pick a
 * model on it for highlights. A connected key alone changes nothing; the pick
 * is what moves highlights off the daily credits.
 */
export const ApiKeyDialog = ({ open, onOpenChange }: Props) => {
    const [connecting, setConnecting] = useState<KeyProvider | null>(null);

    return (
        <Dialog open={open} onOpenChange={onOpenChange}>
            <DialogContent className="sm:max-w-md max-h-[85vh] overflow-y-auto">
                <DialogHeader>
                    <DialogTitle>Use your own key</DialogTitle>
                    <DialogDescription>
                        Connect a key, then pick a model on it for highlights. It&apos;s billed
                        to your key, not your daily credits.
                    </DialogDescription>
                </DialogHeader>

                <KeyConnections expanded={connecting} onExpandedChange={setConnecting} />
                <ModelChoices only="analysis" onConnect={setConnecting} />
            </DialogContent>
        </Dialog>
    );
};
