import { apiFetch } from './client'
import type { UserRole, UserTier } from '@/types/user'

// --- models ---------------------------------------------------------------

/**
 * Who serves a catalog model, on our keys. The catalog is only these: a
 * user's own key reaches its provider's models directly, uncatalogued.
 */
export type ModelProvider = 'opencode' | 'anthropic'
export type AppKeyProvider = ModelProvider
/** Every provider whose model list the console can read. */
export type ListingProvider = 'opencode' | 'opencode-zen' | 'anthropic' | 'openrouter'

export interface AdminModel {
    id: string
    model_id: string
    /** Provider-side id actually sent. Null means model_id goes upstream as-is. */
    upstream_model: string | null
    /**
     * OpenCode model that answers when this one's provider can't (Claude's
     * monthly credits running out, an outage). Null means the global fallback.
     */
    fallback_model: string | null
    provider: ModelProvider
    label: string
    description: string
    enabled: boolean
    min_tier: UserTier
    sort_order: number
    is_provider_default: boolean
    supports_tools: boolean
    /** Weight on (input + output) tokens when charging the daily credit budget. */
    credit_multiplier: number
}

export type AdminModelCreate = Omit<AdminModel, 'id'>
export type AdminModelUpdate = Partial<Omit<AdminModel, 'id' | 'model_id'>>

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

/** One model a provider says it serves. */
export interface UpstreamModel {
    id: string
    /** The provider's display name, when it publishes one (Claude, OpenRouter). */
    name: string | null
    /** The provider has announced a retirement date. */
    deprecated: boolean
    /** OpenRouter only: whether it takes tools. Null where the provider is silent. */
    tools: boolean | null
    /**
     * OpenCode: the wire format it was found answering in, when it isn't chat.
     * Paperstack speaks Messages and Responses too, so those still work;
     * 'none' means it refused all three. Null for chat and other providers.
     */
    format: 'messages' | 'responses' | 'none' | null
    /** Refused in every format Paperstack speaks; it can't be picked. */
    unsupported: boolean
}

export interface UpstreamModelList {
    provider: ListingProvider
    models: UpstreamModel[]
    /** Why `models` is empty, when it is. Typed ids still work. */
    error: string | null
    /** OpenCode only: what a row with no fallback of its own retries on. */
    global_fallback: string | null
}

/**
 * What a provider lists, for the model pickers. A list of what exists, not
 * of what our key may call: tool support is still proven by the smoke script.
 */
export async function fetchUpstreamModels(provider: ListingProvider): Promise<UpstreamModelList> {
    return apiFetch<UpstreamModelList>(`/admin/upstream-models/${provider}`)
}

/**
 * Forget the format a model was found answering in ("Detect again"). Its next
 * call speaks chat and, if refused, detects the format afresh.
 */
export async function forgetModelFormat(
    source: 'opencode-go' | 'opencode-zen',
    modelId: string,
): Promise<void> {
    await apiFetch<void>(
        `/admin/model-formats/${source}/${modelId.split('/').map(encodeURIComponent).join('/')}`,
        { method: 'DELETE' },
    )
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

/**
 * One pool, so one key. The (tier, feature) shape survives because the table
 * and its audit trail are still generic over it.
 */
export type QuotaFeature = 'daily_credits'

export interface TierQuota {
    tier: UserTier
    feature: QuotaFeature
    /** Whole credits per day; -1 means unlimited. */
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

// --- files ----------------------------------------------------------------

/** Why a paper couldn't be copied. Mirrors CopyReason in schemas/admin.py. */
export type CopyReason = 'login' | 'missing' | 'changed' | 'other'

export interface FileCopyStatus {
    /** Whether Paperstack's own storage is set up on the server. */
    configured: boolean
    stored: number
    remaining: number
    /** Papers waiting to be copied, or being copied right now. */
    active: number
    problems: { reason: CopyReason; papers: number; users: number }[]
}

export const fetchFileCopyStatus = () => apiFetch<FileCopyStatus>('/admin/files')

export const startFileCopy = (scope: 'mine' | 'all') =>
    apiFetch<FileCopyStatus>('/admin/files/copy', {
        method: 'POST',
        body: JSON.stringify({ scope }),
    })

export const stopFileCopy = () =>
    apiFetch<FileCopyStatus>('/admin/files/stop', { method: 'POST' })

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

export type DashboardDays = 7 | 30 | 90

/** Parse a `?days=` search param, falling back to 7 for anything
 *  unrecognised (the window selector and detail pages all share this). */
export function parseDays(value: string | null): DashboardDays {
    const n = Number(value)
    if (n === 30 || n === 90) return n
    return 7
}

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
    /** Per-day status='error' count — powers the error overlay on calls charts. */
    errors: number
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

export interface DashboardFeatureDetail {
    feature: UsageFeature
    days: number
    events: number
    errors: number
    distinct_users: number
    input_tokens: number | null
    output_tokens: number | null
    cached_tokens: number | null
    avg_latency_ms: number | null
    series: DashboardUsageDay[]
    models: DashboardModelRow[]
    users: DashboardTopUserRow[]
}

export interface DashboardModelDay {
    date: string
    requests: number
    input_tokens: number | null
    output_tokens: number | null
    cached_tokens: number | null
    errors: number
    avg_latency_ms: number | null
}

export interface DashboardModelKeyModeRow {
    key_mode: string
    requests: number
    input_tokens: number | null
    output_tokens: number | null
    cached_tokens: number | null
}

export interface DashboardModelDetail {
    provider: string
    model: string
    days: number
    requests: number
    errors: number
    /** errors/requests, 0..1. */
    error_rate: number
    input_tokens: number | null
    output_tokens: number | null
    cached_tokens: number | null
    /** cached/input, 0..1 — null when either side was not reported. */
    cache_share: number | null
    avg_latency_ms: number | null
    series: DashboardModelDay[]
    features: DashboardFeatureUsage[]
    key_modes: DashboardModelKeyModeRow[]
}

export interface DashboardUserDetail {
    /** null for the `system` sentinel (user_id IS NULL rows). */
    user_id: string | null
    email: string | null
    display_name: string | null
    is_system: boolean
    days: number
    calls: number
    errors: number
    input_tokens: number | null
    output_tokens: number | null
    cached_tokens: number | null
    /** Days with ≥1 call in the window. */
    active_days: number
    features_used: number
    series: DashboardUsageDay[]
    features: DashboardFeatureUsage[]
    models: DashboardModelRow[]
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

export async function fetchDashboardFeatureDetail(
    feature: UsageFeature,
    days: DashboardDays,
): Promise<DashboardFeatureDetail> {
    return apiFetch<DashboardFeatureDetail>(
        `/admin/dashboard/features/${encodeURIComponent(feature)}?days=${days}`,
    )
}

// OpenRouter model ids contain slashes (`openai/gpt-4o`), so a model id
// can never be a single path segment. Links and API paths encode each id
// segment separately, leaving the slashes literal — `%2F` never appears,
// which sidesteps its flaky round-tripping through routers and proxies.
// The router side matches with a splat (`dashboard/model/:provider/*`)
// and the backend with a `{model:path}` param.

function encodeModelId(model: string): string {
    return model
        .split('/')
        .map(encodeURIComponent)
        .join('/')
}

/** Router path for one model's drill-down page. */
export function modelDetailPath(provider: string, model: string): string {
    return `/admin/dashboard/model/${encodeURIComponent(provider)}/${encodeModelId(model)}`
}

export async function fetchDashboardModelDetail(
    provider: string,
    model: string,
    days: DashboardDays,
): Promise<DashboardModelDetail> {
    return apiFetch<DashboardModelDetail>(
        `/admin/dashboard/models/${encodeURIComponent(provider)}/${encodeModelId(model)}?days=${days}`,
    )
}

// The null top-user row (usage_events with user_id IS NULL) is addressed
// by the literal `system` sentinel — never by a UUID.

/** Router path for one user's drill-down page; null means the system sentinel. */
export function userDetailPath(userId: string | null): string {
    return `/admin/dashboard/user/${userId ?? 'system'}`
}

export async function fetchDashboardUserDetail(
    userId: string,
    days: DashboardDays,
): Promise<DashboardUserDetail> {
    return apiFetch<DashboardUserDetail>(
        `/admin/dashboard/users/${encodeURIComponent(userId)}?days=${days}`,
    )
}
