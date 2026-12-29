import { useQuery } from '@tanstack/react-query'
import { creditsQuery, modelsQuery } from '@/queries'

/** Which model answers, and how many credits there are for it. No number means that
 *  they don't run out, or that people pay for it themselves. */
export function useModel(kind: 'conversation' | 'analysis') {
  const picked = useQuery(modelsQuery).data?.[kind]
  const credits = useQuery(creditsQuery).data
  const isOurs = picked?.source === 'paperstack'
  const isLimited = isOurs && credits !== undefined && credits.credits_total >= 0
  const left = isLimited ? credits.credits_remaining : null
  return {
    model: picked && (isOurs ? picked.label : `${picked.label}, on your own key`),
    left,
    isOut: left !== null && left <= 0,
  }
}

export const OUT_OF_CREDITS = 'You’ve used today’s credits. They refill at midnight UTC.'

/** The model and what is left for it, below something that costs credits. */
export function modelLine({ model, left, isOut }: ReturnType<typeof useModel>): string {
  if (isOut) return OUT_OF_CREDITS
  if (!model || left === null) return model ?? ''
  const count = left < 1 ? 'less than one credit' : `${Math.floor(left)} credits`
  return `${model}, ${count} left today`
}
