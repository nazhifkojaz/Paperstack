import type { DashboardFeatureUsage } from 'api-client'

const short = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 })

/** Nothing means that the provider didn't say, which isn't the same as zero. */
export function amount(value: number | null | undefined): string {
  return value == null ? '—' : short.format(value)
}

export function duration(ms: number | null | undefined): string {
  if (ms == null) return '—'
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`
}

export function percent(share: number | null | undefined): string {
  return share == null ? '—' : `${Math.round(share * 1000) / 10}%`
}

const dayInUtc = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  timeZone: 'UTC',
})

/** The server counts by day in UTC. West of there, the browser's own time would show
 *  the day before. */
export function utcDay(iso: string): string {
  return dayInUtc.format(new Date(`${iso.slice(0, 10)}T00:00:00Z`))
}

export function localDay(iso: string): string {
  return new Date(iso).toLocaleDateString('en-GB', { dateStyle: 'medium' })
}

export function localTime(iso: string): string {
  return new Date(iso).toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' })
}

const FEATURES: Record<DashboardFeatureUsage['feature'], string> = {
  chat: 'Chat',
  explain_paraphrase: 'Explain and paraphrase',
  auto_highlight_quick: 'Automatic highlights, quick',
  auto_highlight_thorough: 'Automatic highlights, thorough',
  summary: 'Summaries',
  collection_insight: 'Collection insights',
  paper_queries: 'Paper queries',
}

export const isFeature = (name: string): name is keyof typeof FEATURES => name in FEATURES

export function featureName(name: string): string {
  return isFeature(name) ? FEATURES[name] : name
}

const PROVIDERS: Record<string, string> = {
  opencode: 'OpenCode',
  anthropic: 'Claude',
  openrouter: 'OpenRouter',
  'opencode-go': 'OpenCode Go',
  'opencode-zen': 'OpenCode Zen',
}

export function providerName(provider: string): string {
  return PROVIDERS[provider] ?? provider
}

type Row = Record<string, string | number | null>

/** A table as a CSV file. */
export function asCsv(rows: Row[]): string {
  const names = Object.keys(rows[0] ?? {})
  const lines = rows.map((row) => names.map((name) => csvCell(row[name] ?? '')))
  return [names.map(csvCell), ...lines].map((cells) => `${cells.join(',')}\n`).join('')
}

function csvCell(value: string | number): string {
  // People choose their own names, and a spreadsheet runs what looks like a formula.
  const text =
    typeof value === 'string' && /^[=+\-@\t\r]/.test(value) ? `'${value}` : String(value)
  return /[",\n\r]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text
}
