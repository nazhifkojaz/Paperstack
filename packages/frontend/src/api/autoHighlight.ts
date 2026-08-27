import { useEffect, useRef } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from './client';

interface AutoHighlightRequest {
    pdf_id: string;
    categories: string[];
    pages?: number[];
    tier?: 'quick' | 'thorough';
}

interface AutoHighlightResponse {
    cache_id: string;
    annotation_set_id: string | null;
    from_cache: boolean;
    highlights_count: number;
    pages_analyzed: string;
    provider_fallback?: boolean;
}

export interface AutoHighlightCacheEntry {
    id: string;
    categories: string[];
    pages: number[];
    status: 'pending' | 'running' | 'complete' | 'failed' | 'cancelled';
    progress_pct: number;
    tier: string;
    created_at: string;
    annotation_set_id: string | null;
    error_message: string | null;
}

/**
 * One daily credit budget across every AI feature. Both figures are whole
 * credits and both are -1 when the tier has no ceiling.
 */
interface QuotaInfo {
    credits_remaining: number;
    credits_total: number;
    reset_at: string;
    has_own_key: boolean;
    providers: string[];
    openrouter_key_mode: 'app' | 'byok';
}

interface ApiKeyCreate {
    provider: 'openrouter';
    api_key: string;
}

interface ApiKeyResponse {
    provider: string;
    key_preview: string;
    created_at: string;
}

/**
 * Refresh the credit meter once a queued generation settles.
 *
 * Summaries and collection insights are background jobs: the POST returns
 * `generating` and the credits are spent afterwards, so invalidating in the
 * mutation refetches a balance that has not moved yet. The polling hooks call
 * this instead and it fires on the transition back to idle — the moment the
 * charge has actually landed. Without it the meter, and `canAnalyze` computed
 * from it, keep showing a budget that is already spent.
 */
export const useRefreshCreditsWhenIdle = (isActive: boolean) => {
    const queryClient = useQueryClient();
    const wasActive = useRef(false);
    useEffect(() => {
        if (wasActive.current && !isActive) {
            queryClient.invalidateQueries({ queryKey: ['auto-highlight-quota'] });
        }
        wasActive.current = isActive;
    }, [isActive, queryClient]);
};

export const useAutoHighlightQuota = (enabled = true) => {
    return useQuery({
        queryKey: ['auto-highlight-quota'],
        queryFn: (): Promise<QuotaInfo> => apiFetch('/auto-highlight/quota'),
        enabled,
    });
};

export const useAnalyzePaper = () => {
    return useMutation({
        mutationFn: (data: AutoHighlightRequest): Promise<AutoHighlightResponse> =>
            apiFetch('/auto-highlight/analyze', {
                method: 'POST',
                body: JSON.stringify(data),
            }),
    });
};

export const useAnalysisStatus = (cacheId: string | null) => {
    return useQuery({
        queryKey: ['analysis-status', cacheId],
        queryFn: (): Promise<AutoHighlightCacheEntry> =>
            apiFetch(`/auto-highlight/cache/entry/${cacheId}`),
        enabled: !!cacheId,
        refetchInterval: (query) => {
            const data = query.state.data as AutoHighlightCacheEntry | undefined;
            // Keep polling if we haven't gotten a terminal status yet
            if (!data || data.status === 'pending' || data.status === 'running') {
                return 2000;
            }
            return false;
        },
        retry: 3,
    });
};

export const cancelAnalysis = (cacheId: string): Promise<AutoHighlightCacheEntry> =>
    apiFetch(`/auto-highlight/cache/entry/${cacheId}/cancel`, {
        method: 'POST',
    });

export const useCancelAnalysis = () => {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: cancelAnalysis,
        onSuccess: (data) => {
            queryClient.invalidateQueries({ queryKey: ['analysis-status', data.id] });
        },
    });
};

export const useCreateApiKey = () => {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: (data: ApiKeyCreate): Promise<ApiKeyResponse> =>
            apiFetch('/settings/api-keys', {
                method: 'POST',
                body: JSON.stringify(data),
            }),
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['auto-highlight-quota'] });
        },
    });
};

export const useDeleteApiKey = () => {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: (provider: string): Promise<void> =>
            apiFetch(`/settings/api-keys/${provider}`, { method: 'DELETE' }),
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['auto-highlight-quota'] });
        },
    });
};
