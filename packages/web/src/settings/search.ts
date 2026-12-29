import type { KeyProvider } from '@/settings/queries'

export type SettingsSearch = {
  /** The key that someone is about to paste. */
  connect?: KeyProvider
}

export function readSettingsSearch({ connect }: Record<string, unknown>): SettingsSearch {
  return connect === 'openrouter' || connect === 'opencode' ? { connect } : {}
}
