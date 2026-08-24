import type { UsageFeature } from '@/api/admin'

/**
 * The frontend's one copy of feature display names. The backend's source
 * of truth is `usage_service.UsageFeature`; this map covers exactly those
 * keys — never copy the slug list into a third place.
 */
export const FEATURE_LABELS: Record<UsageFeature, string> = {
    chat: 'Chat',
    explain_paraphrase: 'Explain & paraphrase',
    auto_highlight_quick: 'Auto-highlight · quick',
    auto_highlight_thorough: 'Auto-highlight · thorough',
    summary: 'Summaries',
    collection_insight: 'Collection insights',
    paper_queries: 'Paper queries',
}

/** Friendly label, falling back to the raw slug for anything unknown. */
export function featureLabel(feature: string): string {
    return FEATURE_LABELS[feature as UsageFeature] ?? feature
}
