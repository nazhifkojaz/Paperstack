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

// --- LLM model preferences ---

export interface LLMModel {
    id: string
    label: string
    description: string
    requires_byok: boolean
    /** Credits charged per weighted token — what makes one model cost more than another. */
    credit_multiplier: number
}

export interface LLMPreferences {
    conversation_model: string | null
    analysis_model: string | null
    openrouter_key_mode: 'app' | 'byok'
}

export type LLMPreferencesUpdate = Partial<Record<keyof LLMPreferences, string | null>>

export async function fetchLLMModels(): Promise<LLMModel[]> {
    const res = await apiFetch<{ models: LLMModel[] }>('/settings/llm-models')
    return res.models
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
