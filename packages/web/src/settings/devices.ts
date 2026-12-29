// The first that fits counts: most browsers also claim to be Chrome or Safari.
const BROWSERS: [RegExp, string][] = [
  [/Edg/, 'Edge'],
  [/OPR/, 'Opera'],
  [/SamsungBrowser/, 'Samsung Internet'],
  [/Firefox|FxiOS/, 'Firefox'],
  [/Chrome|CriOS/, 'Chrome'],
  [/Safari/, 'Safari'],
]
const SYSTEMS: [RegExp, string][] = [
  [/iPhone/, 'an iPhone'],
  [/iPad/, 'an iPad'],
  [/Android/, 'Android'],
  [/Windows/, 'Windows'],
  [/Macintosh/, 'a Mac'],
  [/CrOS/, 'ChromeOS'],
  [/Linux/, 'Linux'],
]

/** "Firefox on Linux", from what the browser says about itself. */
export function deviceName(userAgent: string): string {
  const find = (names: [RegExp, string][]) =>
    names.find(([pattern]) => pattern.test(userAgent))?.[1]
  const browser = find(BROWSERS) ?? 'Unknown browser'
  const system = find(SYSTEMS)
  return system ? `${browser} on ${system}` : browser
}

const DAY = 24 * 60 * 60 * 1000

/** Only as exact as the server is, which notes it once an hour at most. */
export function lastUsed(iso: string, now = new Date()): string {
  const then = new Date(iso)
  const midnight = new Date(now).setHours(0, 0, 0, 0)
  if (then.getTime() >= midnight) return 'Last used today'
  if (then.getTime() >= midnight - DAY) return 'Last used yesterday'
  const day = then.toLocaleDateString('en-GB', { day: 'numeric', month: 'long' })
  return `Last used on ${day}`
}

/** "6 January 2027" */
export function fullDay(iso: string): string {
  return new Date(iso).toLocaleDateString('en-GB', { dateStyle: 'long' })
}
