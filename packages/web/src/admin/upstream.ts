import { useQuery } from '@tanstack/react-query'
import type { AdminModelResponse, UpstreamModelListResponse } from 'api-client'
import { providerName } from '@/admin/format'
import { type Provider, upstreamQuery } from '@/admin/queries'

/** A model at a provider. */
export type Served = { provider: Provider; id: string }
export type Lists = Partial<Record<Provider, UpstreamModelListResponse>>

/** What the providers say they have. One that didn't load is left out. */
export function useLists(): Lists {
  const opencode = useQuery(upstreamQuery('opencode')).data
  const anthropic = useQuery(upstreamQuery('anthropic')).data
  return { ...(opencode && { opencode }), ...(anthropic && { anthropic }) }
}

/** The model that answers when someone picks this one of ours. */
export function servedBy({ provider, upstream_model, model_id }: AdminModelResponse): Served {
  return {
    provider: provider === 'anthropic' ? 'anthropic' : 'opencode',
    id: upstream_model ?? model_id,
  }
}

export type Doubt = { word: string; why: string; isRefused?: true }

/** Why a model may not answer, as far as its provider's list tells. A list that didn't
 *  load tells nothing. */
export function doubtAbout({ provider, id }: Served, lists: Lists): Doubt | null {
  const list = lists[provider]
  if (!list || list.error || list.models.length === 0) return null
  const name = providerName(provider)
  const found = list.models.find((model) => model.id === id)
  if (!found) {
    return {
      word: 'Not listed',
      why: `${name} doesn’t list this model, so it may not answer. Check the spelling.`,
    }
  }
  if (found.unsupported) {
    return {
      word: 'Refused',
      why: `${name} refused this model in every format that Paperstack speaks, so it can’t answer here.`,
      isRefused: true,
    }
  }
  if (found.deprecated) {
    return { word: 'Retiring', why: `${name} is going to stop serving this model.` }
  }
  return null
}

const FORMATS = {
  messages: 'Anthropic’s Messages format',
  responses: 'OpenAI’s Responses format',
}

/** How we talk to a model that doesn't take the usual chat format. Good to know, but
 *  nothing is wrong. */
export function formatOf({ provider, id }: Served, lists: Lists): string | null {
  const format = lists[provider]?.models.find((model) => model.id === id)?.format
  return format === 'messages' || format === 'responses' ? FORMATS[format] : null
}
