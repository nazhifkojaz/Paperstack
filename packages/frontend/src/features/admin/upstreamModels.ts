import { useQuery } from '@tanstack/react-query';
import {
    fetchUpstreamModels,
    type ModelProvider,
    type UpstreamModel,
    type UpstreamModelList,
} from '@/api/admin';

export const PROVIDER_NAME: Record<ModelProvider, string> = {
    opencode: 'OpenCode',
    anthropic: 'Claude',
};

/** What a request on each provider is paid from, as the picker's group note. */
export const PAID_FROM: Record<ModelProvider, string> = {
    anthropic: 'Max plan API credits',
    opencode: 'Go plan',
};

/** Where OpenCode refusals on our key are recorded: our key is on the Go plan. */
export const UNSUPPORTED_SOURCE: Record<ModelProvider, 'opencode-go' | null> = {
    opencode: 'opencode-go',
    anthropic: null,
};

export interface PickerGroup {
    provider: ModelProvider;
    models: UpstreamModel[];
    loading: boolean;
    error: string | null;
}

export interface PickedModel {
    provider: ModelProvider;
    id: string;
}

/**
 * A provider's model list, cached for the session. The server caches too, so
 * this is about not refetching on every panel open, not about the provider.
 */
export function useUpstreamModels(provider: ModelProvider, enabled = true) {
    return useQuery({
        queryKey: ['upstream-models', provider],
        queryFn: () => fetchUpstreamModels(provider),
        staleTime: 5 * 60_000,
        enabled,
    });
}

export function toGroup(
    provider: ModelProvider,
    query: { data?: UpstreamModelList; isPending: boolean; isError: boolean },
): PickerGroup {
    return {
        provider,
        models: query.data?.models ?? [],
        loading: query.isPending,
        error: query.isError
            ? 'Couldn’t reach the server for this list.'
            : (query.data?.error ?? null),
    };
}

/**
 * Whether the provider's own list says anything about `id`. Unknown while the
 * list is loading or failed: a missing list is not evidence of a missing model.
 */
export function listing(
    group: PickerGroup | undefined,
    id: string,
): 'listed' | 'unlisted' | 'retiring' | 'unsupported' | 'unknown' {
    if (!group || group.loading || group.error || group.models.length === 0) return 'unknown';
    const found = group.models.find((m) => m.id === id);
    if (!found) return 'unlisted';
    if (found.unsupported) return 'unsupported';
    return found.deprecated ? 'retiring' : 'listed';
}

export type WireFormat = 'messages' | 'responses';

/** What a format is called where an admin reads it. */
export const FORMAT_NAME: Record<WireFormat, string> = {
    messages: 'Messages',
    responses: 'Responses',
};

/** Spelled out, for a tooltip or a hint. */
export const FORMAT_DETAIL: Record<WireFormat, string> = {
    messages: 'Anthropic’s Messages API',
    responses: 'OpenAI’s Responses API',
};

/**
 * The non-chat format OpenCode was found serving `id` in, if any. Such a
 * model works: Paperstack speaks that format to it. Null for chat, for a
 * model refused everywhere, and while the list is unknown.
 */
export function formatOf(group: PickerGroup | undefined, id: string): WireFormat | null {
    const format = group?.models.find((m) => m.id === id)?.format;
    return format === 'messages' || format === 'responses' ? format : null;
}
