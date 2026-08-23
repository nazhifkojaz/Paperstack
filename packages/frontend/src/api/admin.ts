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

// --- usage dashboard --------------------------------------------------------
//
// Token fields are nullable end to end: null means "the provider reported
// nothing", which is not the same as zero. Render null as "—", never 0.

export type DashboardDays = 7 | 30

export type UsageFeature =
    | 'chat'
    | 'explain_paraphrase'
    | 'auto_highlight_quick'
    | 'auto_highlight_thorough'
    | 'summary'
    | 'collection_insight'
    | 'paper_queries'

export interface DashboardOverview {
    total_users: number
    signups_7d: number
    signups_30d: number
    active_users_today: number
    events_today: number
    errors_today: number
    tokens_in_today: number | null
    tokens_out_today: number | null
    tokens_cached_today: number | null
}

export interface DashboardUsageDay {
    date: string
    events: number
    input_tokens: number | null
    output_tokens: number | null
    cached_tokens: number | null
    active_users: number
}

export interface DashboardFeatureUsage {
    feature: UsageFeature
    events: number
    input_tokens: number | null
    output_tokens: number | null
    cached_tokens: number | null
}

export interface DashboardGrowthDay {
    date: string
    signups: number
}

export interface DashboardActivityDay {
    date: string
    pdfs: number
    chat_messages: number
}

export interface DashboardUsageResponse {
    days: number
    series: DashboardUsageDay[]
    features: DashboardFeatureUsage[]
    growth: DashboardGrowthDay[]
    activity: DashboardActivityDay[]
}

export interface DashboardModelRow {
    model: string
    provider: string
    /** 'app' = in-house key (costs money), 'byok' = the user's own key. */
    key_mode: string
    requests: number
    input_tokens: number | null
    output_tokens: number | null
    cached_tokens: number | null
    avg_latency_ms: number | null
    errors: number
}

export interface DashboardModelsResponse {
    days: number
    models: DashboardModelRow[]
}

export interface DashboardTopUserRow {
    user_id: string | null
    email: string | null
    display_name: string | null
    events: number
    input_tokens: number | null
    output_tokens: number | null
    cached_tokens: number | null
    total_tokens: number | null
}

export interface DashboardTopUsersResponse {
    days: number
    users: DashboardTopUserRow[]
}

export async function fetchDashboardOverview(): Promise<DashboardOverview> {
    return apiFetch<DashboardOverview>('/admin/dashboard/overview')
}

export async function fetchDashboardUsage(days: DashboardDays): Promise<DashboardUsageResponse> {
    return apiFetch<DashboardUsageResponse>(`/admin/dashboard/usage?days=${days}`)
}

export async function fetchDashboardModels(days: DashboardDays): Promise<DashboardModelsResponse> {
    return apiFetch<DashboardModelsResponse>(`/admin/dashboard/models?days=${days}`)
}

export async function fetchDashboardTopUsers(days: DashboardDays): Promise<DashboardTopUsersResponse> {
    return apiFetch<DashboardTopUsersResponse>(`/admin/dashboard/users/top?days=${days}`)
}
