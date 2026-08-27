import { UNLIMITED_CREDITS, creditsFraction, formatCredits } from '@/lib/credits';

/**
 * The daily credit budget as one meter.
 *
 * One pool across every AI feature, so there is one bar rather than five
 * counters — what a user wants to know is how much room is left, not which
 * feature they have most of.
 */
export function CreditMeter({ remaining, total }: { remaining: number; total: number }) {
    // The API reports -1/-1 for a budget with no ceiling. A bar for something
    // that never empties would be worse than nothing.
    if (total <= UNLIMITED_CREDITS) {
        return (
            <div className="flex items-center justify-between text-xs">
                <span className="text-muted-foreground">Credits</span>
                <span>Unlimited</span>
            </div>
        );
    }

    const fraction = creditsFraction(remaining, total);
    const empty = remaining <= 0;

    return (
        <div className="flex flex-col gap-1">
            <div className="flex items-center justify-between text-xs">
                <span className="text-muted-foreground">Credits</span>
                <span className={empty ? 'text-destructive font-medium' : ''}>
                    {formatCredits(remaining)} / {formatCredits(total)}
                </span>
            </div>
            <div
                role="progressbar"
                aria-label="Daily credits remaining"
                aria-valuemin={0}
                aria-valuemax={total}
                aria-valuenow={Math.max(0, remaining)}
                className="h-1 w-full overflow-hidden rounded-full bg-secondary"
            >
                <div
                    className={`h-full rounded-full transition-[width] ${empty ? 'bg-destructive' : 'bg-primary'}`}
                    style={{ width: `${fraction * 100}%` }}
                />
            </div>
        </div>
    );
}
