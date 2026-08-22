import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { apiFetch, ApiError } from './client';

export type GraphEdgeType = 'semantic' | 'cites' | 'shared';

export interface GraphNode {
    id: string;
    title: string;
    year: number | null;
    tldr: string | null;
    has_embedding: boolean;
    has_refs: boolean;
}

export interface GraphEdge {
    source: string;
    target: string;
    type: GraphEdgeType;
    weight: number;
}

export interface CollectionGraph {
    nodes: GraphNode[];
    edges: GraphEdge[];
    paper_count: number;
    total_members: number;
    truncated: boolean;
    no_embedding_count: number;
    no_refs_count: number;
}

export interface CollectionGraphResponse {
    collection_id: string;
    kind: 'graph';
    status: 'generating' | 'complete' | 'failed';
    progress_pct: number;
    is_stale: boolean;
    payload: CollectionGraph | null;
    error_message: string | null;
    model: string | null;
    generated_at: string | null;
}

// 404 = no graph row yet -> resolve to null instead of erroring.
const fetchGraphOrNull = async (
    collectionId: string,
): Promise<CollectionGraphResponse | null> => {
    try {
        return await apiFetch<CollectionGraphResponse>(
            `/collections/${collectionId}/graph`,
        );
    } catch (e) {
        if (e instanceof ApiError && e.status === 404) return null;
        throw e;
    }
};

export const useCollectionGraph = (collectionId: string | null) => {
    return useQuery({
        queryKey: ['collection-graph', collectionId],
        queryFn: () => fetchGraphOrNull(collectionId!),
        enabled: !!collectionId,
        refetchInterval: (query) => {
            const data = query.state.data as CollectionGraphResponse | null;
            return data?.status === 'generating' ? 2500 : false;
        },
    });
};

export const useBuildCollectionGraph = () => {
    const queryClient = useQueryClient();
    return useMutation<CollectionGraphResponse, Error, string>({
        mutationFn: (collectionId: string) =>
            apiFetch<CollectionGraphResponse>(
                `/collections/${collectionId}/graph`,
                { method: 'POST' },
            ),
        onSuccess: (data, collectionId) => {
            queryClient.setQueryData(['collection-graph', collectionId], data);
        },
    });
};
