import { apiFetch } from './client'
import type { User } from '@/types/user'

export async function updateStorageProvider(provider: 'github' | 'google'): Promise<User> {
    return apiFetch<User>('/settings/storage-provider', {
        method: 'PATCH',
        body: JSON.stringify({ storage_provider: provider }),
    })
}

interface ConnectedAccount {
    provider: string
    display_name: string
}

export async function fetchConnectedAccounts(): Promise<ConnectedAccount[]> {
    const res = await apiFetch<{ accounts: ConnectedAccount[] }>('/settings/connected-accounts')
    return res.accounts
}

// --- Models: who pays for each pick ---

/**
 * Who pays for a pick. 'paperstack' is our keys and the user's daily
 * credits; the rest are the user's own keys, billed by that provider.
 */
export type ModelSource = 'paperstack' | 'openrouter' | 'opencode-go' | 'opencode-zen'

/**
 * One pick. The server always names the model: a 'paperstack' pick that was
 * never made reads back as the default (PaperFast unless /admin says otherwise).
 */
export interface ModelChoice {
    source: ModelSource
    model: string | null
}

export interface LLMPreferences {
    /** Chat and explain. */
    conversation: ModelChoice
    /** Highlights and summaries. */
    analysis: ModelChoice
}

/** Absent leaves a pick alone. */
export type LLMPreferencesUpdate = Partial<LLMPreferences>

export interface SourceModel {
    id: string
    /** Paperstack: the name people see. Others: the provider's display name. */
    label: string | null
    /** Paperstack only. */
    description: string | null
    /** Paperstack only: weight on tokens against the daily credits. */
    credit_multiplier: number | null
    /** Paperstack only: needs the paid tier. */
    paid_only: boolean
    /** Whether the provider says it takes tools; null when it doesn't say. */
    tools: boolean | null
    /** Known not to work here (OpenCode refused it in every format). */
    unsupported: boolean
    deprecated: boolean
}

export interface SourceGroup {
    source: ModelSource
    /** Pickable now: always for Paperstack, otherwise a key that reaches it. */
    connected: boolean
    /** Empty when not connected. */
    models: SourceModel[]
    /** The size of the provider's list, to invite with when not connected. */
    model_count: number
    error: string | null
}

export async function fetchModelSources(): Promise<SourceGroup[]> {
    const res = await apiFetch<{ sources: SourceGroup[] }>('/settings/model-sources')
    return res.sources
}

export async function fetchLLMPreferences(): Promise<LLMPreferences> {
    return apiFetch<LLMPreferences>('/settings/llm-preferences')
}

export async function updateLLMPreferences(data: LLMPreferencesUpdate): Promise<LLMPreferences> {
    return apiFetch<LLMPreferences>('/settings/llm-preferences', {
        method: 'PATCH',
        body: JSON.stringify(data),
    })
}

// --- Your own keys ---

export type KeyProvider = 'openrouter' | 'opencode'

/** One connected key. Never the key itself. */
export interface ApiKeyInfo {
    provider: KeyProvider
    key_preview: string
    created_at: string
    verified_at: string | null
    /** OpenCode: the plans the key reaches, 'go' and/or 'zen'. */
    plans: string[] | null
    /** OpenRouter, from a live check only (connect or check again). */
    is_free_tier: boolean | null
    /** Dollars left under the key's limit; null when there's no limit. */
    limit_remaining: number | null
}

export async function fetchApiKeys(): Promise<ApiKeyInfo[]> {
    const res = await apiFetch<{ keys: ApiKeyInfo[] }>('/settings/api-keys')
    return res.keys
}

/** Checks the key with its provider, and stores it only if it's accepted. */
export async function connectApiKey(provider: KeyProvider, apiKey: string): Promise<ApiKeyInfo> {
    return apiFetch<ApiKeyInfo>('/settings/api-keys', {
        method: 'POST',
        body: JSON.stringify({ provider, api_key: apiKey }),
    })
}

export async function recheckApiKey(provider: KeyProvider): Promise<ApiKeyInfo> {
    return apiFetch<ApiKeyInfo>(`/settings/api-keys/${provider}/check`, { method: 'POST' })
}

/** Removes the key; any pick it paid for goes back to Paperstack. */
export async function deleteApiKey(provider: KeyProvider): Promise<void> {
    await apiFetch<void>(`/settings/api-keys/${provider}`, { method: 'DELETE' })
}

/**
 * Everything that reads keys, picks or sources. A key change can move picks
 * back to Paperstack and changes which sources are open, so all of it
 * refetches together.
 */
export const MODEL_SETTINGS_QUERY_KEYS = [
    ['api-keys'],
    ['model-sources'],
    ['llm-preferences'],
    ['auto-highlight-quota'],
] as const
