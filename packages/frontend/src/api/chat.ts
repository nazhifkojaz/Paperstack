import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { apiFetch } from './client';
import { useAuthStore } from '@/stores/authStore';
import { API_URL } from '@/lib/config';

// --- Types ---

export interface Conversation {
    id: string;
    pdf_id: string | null;
    collection_id: string | null;
    title: string | null;
    created_at: string;
    updated_at: string;
}

export interface ContextChunk {
    chunk_id: string;
    page_number: number;
    snippet: string;
    pdf_id?: string;
    pdf_title?: string;
    end_page_number?: number;
    section_title?: string;
    section_level?: number;
}

/**
 * One record of the agent harness's activity trace.
 * kind: 'tool_call' | 'tool_result' | 'grounding_nudge' | 'budget_exhausted'
 *       | 'intent_gate' — open set, unknown kinds must render harmlessly.
 * status: 'running' | 'ok' | 'error' | 'short_circuit'.
 */
export interface AgentStep {
    n: number;
    kind: string;
    status: string;
    tool?: string;
    args?: Record<string, unknown>;
    summary?: string;
    duration_ms?: number;
}

/** How the reply was produced; anything but 'agent' is a fallback worth badging. */
export type ChatMode = 'agent' | 'agent_text' | 'oneshot';

export interface ChatMessage {
    id: string;
    role: 'user' | 'assistant';
    content: string;
    context_chunks: ContextChunk[] | null;
    /** Agent-harness activity trace; null on one-shot / legacy messages. */
    agent_steps?: AgentStep[] | null;
    created_at: string;
}

interface SemanticSearchRequest {
    query: string;
    collection_id?: string;
    limit?: number;
}

export interface SemanticSearchResult {
    pdf_id: string;
    pdf_title: string;
    page_number: number;
    snippet: string;
    score: number;
}

interface ExplainRequest {
    pdf_id: string;
    annotation_id: string;
    selected_text: string;
    page_number: number;
}

export type ParaphraseLevel = 'same' | 'simpler' | 'plain';

interface ParaphraseRequest extends ExplainRequest {
    level?: ParaphraseLevel;
}

interface ExplainResponse {
    explanation: string;
    note_content: string | null;
    metadata?: Record<string, unknown> | null;
    explain_paraphrase_remaining: number;
    provider_fallback?: boolean;
}

interface ParaphraseResponse {
    paraphrase: string;
    note_content: string | null;
    metadata?: Record<string, unknown> | null;
    explain_paraphrase_remaining: number;
    provider_fallback?: boolean;
}

// --- Hooks ---

export const useConversations = (pdfId?: string, collectionId?: string) => {
    const params = new URLSearchParams();
    if (pdfId) params.set('pdf_id', pdfId);
    if (collectionId) params.set('collection_id', collectionId);
    const query = params.toString() ? `?${params}` : '';

    return useQuery({
        queryKey: ['chat-conversations', pdfId, collectionId],
        queryFn: (): Promise<Conversation[]> =>
            apiFetch(`/chat/conversations${query}`),
        enabled: !!(pdfId || collectionId),
    });
};

export const useCreateConversation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: (data: { pdf_id?: string; collection_id?: string }): Promise<Conversation> =>
            apiFetch('/chat/conversations', {
                method: 'POST',
                body: JSON.stringify(data),
            }),
        onSuccess: (conv) => {
            queryClient.invalidateQueries({
                queryKey: ['chat-conversations', conv.pdf_id, conv.collection_id],
            });
        },
    });
};

export const useChatHistory = (conversationId: string | null) => {
    return useQuery({
        queryKey: ['chat-history', conversationId],
        queryFn: (): Promise<ChatMessage[]> =>
            apiFetch(`/chat/conversations/${conversationId}/messages`),
        enabled: !!conversationId,
    });
};

export const useDeleteConversation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: (conversationId: string): Promise<void> =>
            apiFetch(`/chat/conversations/${conversationId}`, { method: 'DELETE' }),
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['chat-conversations'] });
        },
    });
};

export const useSemanticSearch = () => {
    return useMutation({
        mutationFn: (data: SemanticSearchRequest): Promise<SemanticSearchResult[]> =>
            apiFetch('/chat/semantic-search', {
                method: 'POST',
                body: JSON.stringify(data),
            }),
    });
};

export const useExplainAnnotation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: (data: ExplainRequest): Promise<ExplainResponse> =>
            apiFetch('/chat/explain', {
                method: 'POST',
                body: JSON.stringify(data),
            }),
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['annotations'] });
        },
    });
};

export const useParaphraseAnnotation = () => {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: (data: ParaphraseRequest): Promise<ParaphraseResponse> =>
            apiFetch('/chat/paraphrase', {
                method: 'POST',
                body: JSON.stringify(data),
            }),
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['annotations'] });
        },
    });
};

export interface StreamDone {
    messageId: string;
    chunks: ContextChunk[];
    providerFallback: boolean;
    /** Full step records from the agent run; null on legacy/one-shot streams. */
    agentSteps: AgentStep[] | null;
    /** Reply mode from the typed protocol; null on legacy streams. */
    mode: ChatMode | null;
}

export async function streamChat(params: {
    conversationId: string;
    message: string;
    onToken: (token: string) => void;
    onStep?: (step: AgentStep) => void;
    onDone: (done: StreamDone) => void;
    onError: (err: Error) => void;
    signal?: AbortSignal;
}): Promise<void> {
    const token = useAuthStore.getState().accessToken;
    const res = await fetch(
        `${API_URL}/chat/conversations/${params.conversationId}/stream`,
        {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                ...(token ? { Authorization: `Bearer ${token}` } : {}),
            },
            body: JSON.stringify({ content: params.message }),
            signal: params.signal,
        },
    );

    if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: 'Chat request failed' }));
        params.onError(new Error(err.detail || `HTTP ${res.status}`));
        return;
    }

    if (!res.body) {
        params.onError(new Error('No response body received from server'));
        return;
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const parts = buffer.split('\n\n');
        buffer = parts.pop()!;
        for (const part of parts) {
            if (!part.startsWith('data: ')) continue;
            let data: Record<string, unknown>;
            try {
                data = JSON.parse(part.slice(6));
            } catch {
                // malformed SSE line — skip
                continue;
            }
            // `type` is authoritative on the agent path; token/done/error also
            // mirror their legacy keys, so those branches serve both protocols.
            // Step events exist only typed — legacy streams never emit them.
            if (data.type === 'step') {
                if (data.step) params.onStep?.(data.step as AgentStep);
                continue;
            }
            if (data.error) {
                params.onError(new Error(String(data.error)));
                return;
            }
            if (data.token) params.onToken(data.token as string);
            if (data.done) {
                params.onDone({
                    messageId: data.message_id as string,
                    chunks: (data.context_chunks as ContextChunk[] | undefined) ?? [],
                    providerFallback: (data.provider_fallback as boolean | undefined) ?? false,
                    agentSteps: (data.agent_steps as AgentStep[] | undefined) ?? null,
                    mode: (data.mode as ChatMode | undefined) ?? null,
                });
            }
        }
    }
}
