import { apiFetch } from './client'
import type { UserRole, UserTier } from '@/types/user'

// --- models ---------------------------------------------------------------

export interface AdminModel {
    id: string
    model_id: string
    provider: 'opencode' | 'openrouter'
    label: string
    description: string
    requires_byok: boolean
    enabled: boolean
    min_tier: UserTier
    sort_order: number
    is_provider_default: boolean
}

export type AdminModelCreate = Omit<AdminModel, 'id'>
export type AdminModelUpdate = Partial<Omit<AdminModel, 'id' | 'model_id' | 'provider'>>

export async function fetchAdminModels(): Promise<AdminModel[]> {
    const res = await apiFetch<{ models: AdminModel[] }>('/admin/models')
    return res.models
}

export async function createAdminModel(data: Partial<AdminModelCreate>): Promise<AdminModel> {
    return apiFetch<AdminModel>('/admin/models', {
        method: 'POST',
        body: JSON.stringify(data),
    })
}

export async function updateAdminModel(id: string, data: AdminModelUpdate): Promise<AdminModel> {
    return apiFetch<AdminModel>(`/admin/models/${id}`, {
        method: 'PATCH',
        body: JSON.stringify(data),
    })
}

export async function deleteAdminModel(id: string): Promise<void> {
    await apiFetch<void>(`/admin/models/${id}`, { method: 'DELETE' })
}

export async function reorderAdminModels(orderedIds: string[]): Promise<AdminModel[]> {
    const res = await apiFetch<{ models: AdminModel[] }>('/admin/models/reorder', {
        method: 'PATCH',
        body: JSON.stringify({ ordered_ids: orderedIds }),
    })
    return res.models
}

// --- tiers ----------------------------------------------------------------

export type QuotaFeature =
    | 'chat'
    | 'explain_paraphrase'
    | 'auto_highlight_quick'
    | 'auto_highlight_thorough'
    | 'summary'

export interface TierQuota {
    tier: UserTier
    feature: QuotaFeature
    daily_limit: number
}

export async function fetchTierQuotas(): Promise<TierQuota[]> {
    const res = await apiFetch<{ quotas: TierQuota[] }>('/admin/tiers')
    return res.quotas
}

export async function updateTierQuotas(quotas: TierQuota[]): Promise<TierQuota[]> {
    const res = await apiFetch<{ quotas: TierQuota[] }>('/admin/tiers', {
        method: 'PATCH',
        body: JSON.stringify({ quotas }),
    })
    return res.quotas
}

// --- users ----------------------------------------------------------------

export interface AdminUser {
    id: string
    email: string | null
    display_name: string | null
    role: UserRole
    tier: UserTier
    created_at: string | null
}

export interface AdminUserPage {
    users: AdminUser[]
    total: number
    limit: number
    offset: number
}

export async function fetchAdminUsers(params: {
    q?: string
    limit?: number
    offset?: number
}): Promise<AdminUserPage> {
    const search = new URLSearchParams()
    if (params.q) search.set('q', params.q)
    if (params.limit != null) search.set('limit', String(params.limit))
    if (params.offset != null) search.set('offset', String(params.offset))
    const query = search.toString()
    return apiFetch<AdminUserPage>(`/admin/users${query ? `?${query}` : ''}`)
}

export async function updateAdminUser(
    id: string,
    data: { role?: UserRole; tier?: UserTier },
): Promise<AdminUser> {
    return apiFetch<AdminUser>(`/admin/users/${id}`, {
        method: 'PATCH',
        body: JSON.stringify(data),
    })
}

export async function resetAdminUserQuota(id: string): Promise<AdminUser> {
    return apiFetch<AdminUser>(`/admin/users/${id}/reset-quota`, { method: 'POST' })
}

// --- settings -------------------------------------------------------------

export interface AdminSetting {
    key: string
    label: string
    description: string
    type: 'int' | 'float' | 'bool' | 'str'
    value: unknown
    default: unknown
    is_overridden: boolean
    minimum: number | null
    maximum: number | null
    choices: string[] | null
}

export async function fetchAdminSettings(): Promise<AdminSetting[]> {
    const res = await apiFetch<{ settings: AdminSetting[] }>('/admin/settings')
    return res.settings
}

/** `null` for a key clears its override and restores the environment value. */
export async function updateAdminSettings(
    values: Record<string, unknown>,
): Promise<AdminSetting[]> {
    const res = await apiFetch<{ settings: AdminSetting[] }>('/admin/settings', {
        method: 'PATCH',
        body: JSON.stringify({ values }),
    })
    return res.settings
}

// --- audit ----------------------------------------------------------------

export interface AuditEntry {
    id: string
    actor_user_id: string | null
    actor_email: string | null
    action: string
    target_type: string
    target_id: string | null
    before: Record<string, unknown> | null
    after: Record<string, unknown> | null
    created_at: string
}

export interface AuditPage {
    entries: AuditEntry[]
    total: number
    limit: number
    offset: number
}

export async function fetchAuditEntries(params: {
    action?: string
    limit?: number
    offset?: number
}): Promise<AuditPage> {
    const search = new URLSearchParams()
    if (params.action) search.set('action', params.action)
    if (params.limit != null) search.set('limit', String(params.limit))
    if (params.offset != null) search.set('offset', String(params.offset))
    const query = search.toString()
    return apiFetch<AuditPage>(`/admin/audit${query ? `?${query}` : ''}`)
}
