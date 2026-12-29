import { queryOptions, useMutation, useQueryClient } from '@tanstack/react-query'
import {
  dashboardFeatureDetail,
  type DashboardFeatureDetailData,
  dashboardModelDetail,
  dashboardModels,
  dashboardOverview,
  dashboardTopUsers,
  dashboardUsage,
  dashboardUserDetail,
  type DaysWindow,
  getFileCopyStatus,
  getJobsStatus,
  listAuditEntries,
  listModels,
  listSettings,
  listTierQuotas,
  listUpstream,
  listUsers,
} from 'api-client'
import { ask } from '@/api'

export type Feature = DashboardFeatureDetailData['path']['feature']
/** Who can serve our own models. */
export type Provider = 'opencode' | 'anthropic'

export const PER_PAGE = 25

export const overviewQuery = queryOptions({
  queryKey: ['admin', 'overview'],
  queryFn: ({ signal }) => ask(dashboardOverview({ signal })),
})

export const usageQuery = (days: DaysWindow) =>
  queryOptions({
    queryKey: ['admin', 'usage', days],
    queryFn: ({ signal }) => ask(dashboardUsage({ query: { days }, signal })),
  })

export const modelUsageQuery = (days: DaysWindow) =>
  queryOptions({
    queryKey: ['admin', 'model usage', days],
    queryFn: async ({ signal }) =>
      (await ask(dashboardModels({ query: { days }, signal }))).models,
  })

export const topUsersQuery = (days: DaysWindow) =>
  queryOptions({
    queryKey: ['admin', 'top users', days],
    queryFn: async ({ signal }) =>
      (await ask(dashboardTopUsers({ query: { days }, signal }))).users,
  })

export const featureQuery = (feature: Feature, days: DaysWindow) =>
  queryOptions({
    queryKey: ['admin', 'feature', feature, days],
    queryFn: ({ signal }) =>
      ask(dashboardFeatureDetail({ path: { feature }, query: { days }, signal })),
  })

export const oneModelQuery = (provider: string, model: string, days: DaysWindow) =>
  queryOptions({
    queryKey: ['admin', 'one model', provider, model, days],
    queryFn: ({ signal }) =>
      ask(dashboardModelDetail({ path: { provider, model }, query: { days }, signal })),
  })

/** "system" stands for work that nobody asked for. */
export const oneUserQuery = (userId: string, days: DaysWindow) =>
  queryOptions({
    queryKey: ['admin', 'one user', userId, days],
    queryFn: ({ signal }) =>
      ask(dashboardUserDetail({ path: { user_id: userId }, query: { days }, signal })),
  })

export const catalogQuery = queryOptions({
  queryKey: ['admin', 'catalog'],
  queryFn: async ({ signal }) =>
    (await ask(listModels({ signal }))).models.sort(
      // Two can have the same number, and then have to stay where they are.
      (a, b) => a.sort_order - b.sort_order || a.model_id.localeCompare(b.model_id),
    ),
})

/** The models that a provider says it has. */
export const upstreamQuery = (provider: Provider) =>
  queryOptions({
    queryKey: ['admin', 'upstream', provider],
    queryFn: ({ signal }) => ask(listUpstream({ path: { provider }, signal })),
    staleTime: 5 * 60_000,
  })

export const tiersQuery = queryOptions({
  queryKey: ['admin', 'budgets'],
  queryFn: async ({ signal }) => (await ask(listTierQuotas({ signal }))).quotas,
})

export const peopleQuery = (q = '', page = 1, limit = PER_PAGE) =>
  queryOptions({
    queryKey: ['admin', 'people', q, page, limit],
    queryFn: ({ signal }) =>
      ask(listUsers({ query: { ...(q && { q }), limit, offset: (page - 1) * limit }, signal })),
  })

export const valuesQuery = queryOptions({
  queryKey: ['admin', 'values'],
  queryFn: async ({ signal }) => (await ask(listSettings({ signal }))).settings,
})

export const auditQuery = (page = 1) =>
  queryOptions({
    queryKey: ['admin', 'audit', page],
    queryFn: ({ signal }) =>
      ask(
        listAuditEntries({
          query: { limit: PER_PAGE, offset: (page - 1) * PER_PAGE },
          signal,
        }),
      ),
  })

export const filesQuery = queryOptions({
  queryKey: ['admin', 'files'],
  queryFn: ({ signal }) => ask(getFileCopyStatus({ signal })),
  refetchInterval: ({ state }) => (state.data?.active ? 3000 : false),
})

export const jobsQuery = queryOptions({
  queryKey: ['admin', 'jobs'],
  queryFn: ({ signal }) => ask(getJobsStatus({ signal })),
  refetchInterval: ({ state }) =>
    state.data && state.data.waiting + state.data.running > 0 ? 5000 : false,
})

/** For a change by an admin. It can concern everyone and every page, so everything is
 *  asked for again. `isPending` lasts until the new state is on the screen. */
export function useAdminChange<Input, Result>(
  change: (input: Input) => Promise<Result>,
  onDone?: () => void,
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: change,
    onSuccess: async () => {
      await queryClient.invalidateQueries()
      onDone?.()
    },
  })
}
