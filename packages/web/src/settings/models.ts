import type { SourceGroup, SourceModel } from 'api-client'
import type { KeyProvider } from '@/settings/queries'

export type Source = SourceGroup['source']
export type PickKind = 'conversation' | 'analysis'

export const PICKS: Record<PickKind, { name: string; use: string }> = {
  conversation: { name: 'Chat and explain', use: 'Answers your questions.' },
  analysis: {
    name: 'Highlights and summaries',
    use: 'Reads whole papers, and writes briefings about collections.',
  },
}

type SourceInfo = { name: string; key: KeyProvider | null; payment: string }

export const SOURCES: Record<Source, SourceInfo> = {
  paperstack: { name: 'Paperstack', key: null, payment: 'Uses your daily credits' },
  openrouter: {
    name: 'OpenRouter',
    key: 'openrouter',
    payment: 'Paid with your OpenRouter key',
  },
  'opencode-go': {
    name: 'OpenCode Go',
    key: 'opencode',
    payment: 'Included in your OpenCode Go plan',
  },
  'opencode-zen': {
    name: 'OpenCode Zen',
    key: 'opencode',
    payment: 'Paid from your OpenCode Zen balance',
  },
}

/** What a model is called. Ours have a name of their own. The others go by their id,
 *  because names aren't unique there. */
export function modelName(source: Source, { id, label }: SourceModel): string {
  return source === 'paperstack' ? (label ?? id) : id
}

/** Why a model can't be picked, or null if it can. */
export function whyNot(model: SourceModel, tier: string | undefined): string | null {
  if (model.paid_only && tier !== 'paid') return 'Paid plan only'
  if (model.unsupported) return 'Doesn’t work here yet'
  return null
}

/** How fast a model uses up credits, compared to the plainest one. */
export function creditRate(model: SourceModel): string | null {
  const rate = model.credit_multiplier
  return rate ? `${rate}× credits` : null
}

/** The models that have every word in their id or name. */
export function matching(models: SourceModel[], typed: string): SourceModel[] {
  const words = typed.toLowerCase().split(/\s+/).filter(Boolean)
  return models.filter(({ id, label }) => {
    const text = `${id} ${label ?? ''}`.toLowerCase()
    return words.every((word) => text.includes(word))
  })
}
