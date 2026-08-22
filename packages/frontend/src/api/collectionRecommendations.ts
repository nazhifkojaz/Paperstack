import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from './client';

export interface RecommendedPaper {
    openalex_id: string;
    title: string | null;
    authors: string[];
    year: number | null;
    doi: string | null;
    cited_by_count: number;
}

export interface RecommendationsResponse {
    suggestions: RecommendedPaper[];
    papers_total: number;
    papers_with_refs: number;
    papers_without_doi: number;
    // Cache metadata (server caches the payload as a CollectionInsight row).
    is_stale?: boolean;
    generated_at?: string | null;
}

export const useCollectionRecommendations = (
    collectionId: string | null,
    enabled: boolean,
) => {
    return useQuery({
        queryKey: ['collection-recommendations', collectionId],
        queryFn: (): Promise<RecommendationsResponse> =>
            apiFetch(`/collections/${collectionId}/recommendations`),
        enabled: !!collectionId && enabled,
        staleTime: 30 * 60_000, // refs are cached server-side; refetch is cheap but pointless
        retry: 1,
    });
};

// Force a server-side recompute (?refresh=true), bypassing the cached row, and
// write the fresh payload back into the query cache.
export const useRefreshCollectionRecommendations = (collectionId: string | null) => {
    const queryClient = useQueryClient();
    return useMutation<RecommendationsResponse, Error, void>({
        mutationFn: (): Promise<RecommendationsResponse> =>
            apiFetch(`/collections/${collectionId}/recommendations?refresh=true`),
        onSuccess: (data) => {
            queryClient.setQueryData(
                ['collection-recommendations', collectionId],
                data,
            );
        },
    });
};
