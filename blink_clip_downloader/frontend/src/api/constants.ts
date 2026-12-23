import type { AiProvider } from './types'

// Single source of truth for the provider→label map that used to be
// duplicated verbatim in three places (Status, AI, Usage tabs) in the
// pre-Vue `_HTML` script.
export const PROVIDER_LABELS: Record<AiProvider, string> = {
  ollama: 'Ollama (Local/LAN)',
  ollama_cloud: 'Ollama Cloud',
  moondream_cloud: 'Moondream Cloud',
  moondream_local: 'Moondream Local (0.5B)',
  anthropic: 'Anthropic (Claude)',
  openai: 'OpenAI (GPT)',
  huggingface: 'Hugging Face',
  replicate: 'Replicate',
}

export function providerLabel(provider?: string): string {
  if (!provider) return '—'
  return PROVIDER_LABELS[provider as AiProvider] ?? provider
}

/** Blink's battery_state is normalized lowercase by the backend ("ok",
 * "low"), but treat anything other than exactly "low" as normal rather
 * than allow-listing "ok" specifically — an unrecognized future value from
 * Blink should read as "nothing to worry about", not silently render as
 * the alarming state. Shared by the Status tab's BatteryStatusStrip and
 * the Sync Module tab's SyncModuleCameraCard. */
export function isBatteryLow(state: string | null | undefined): boolean {
  return state === 'low'
}

/** A camera's temperature as "21.5°C", or null when it reports none. Blink
 * sends degrees Celsius and Fahrenheit; Celsius is what the tiles show, the
 * Fahrenheit reading is in the tooltip and the history window. */
export function fmtTemperatureC(c: number | null | undefined): string | null {
  return c == null ? null : `${c.toFixed(1)}°C`
}

export function fmtTemperatureF(f: number | null | undefined): string | null {
  return f == null ? null : `${f.toFixed(1)}°F`
}

export function fmtNum(n: number | null | undefined): string {
  if (n == null || n === 0) return '0'
  if (n >= 1_000_000) return (n / 1_000_000).toFixed(2) + 'M'
  if (n >= 1_000) return (n / 1_000).toFixed(1) + 'K'
  return String(n)
}

export function fmtCost(cost: number | null | undefined): string {
  if (cost == null) return 'N/A'
  return cost < 0.001 ? '<$0.001' : '$' + cost.toFixed(4)
}

/** US dollars to the cent, for budget amounts (`fmtCost` keeps the small
 *  per-clip costs readable instead). */
export function fmtUsd(amount: number): string {
  return '$' + amount.toFixed(2)
}

export function fmtTs(ts: string | null | undefined): string {
  if (!ts) return ''
  try {
    return new Date(ts).toLocaleString()
  } catch {
    return ts
  }
}

export function fmtRelative(ts: string | null | undefined): string {
  if (!ts) return ''
  const d = (Date.now() - new Date(ts).getTime()) / 1000
  if (d < 60) return 'just now'
  if (d < 3600) return Math.floor(d / 60) + 'm ago'
  if (d < 86400) return Math.floor(d / 3600) + 'h ago'
  return Math.floor(d / 86400) + 'd ago'
}

export function fmtSize(bytes: number | null | undefined): string {
  if (!bytes) return ''
  if (bytes >= 1_073_741_824) return (bytes / 1_073_741_824).toFixed(2) + ' GB'
  if (bytes >= 1_048_576) return (bytes / 1_048_576).toFixed(1) + ' MB'
  return (bytes / 1024).toFixed(0) + ' KB'
}

// Used storage as the backend reports it (`used_mb`, whole MB). Under 1 GB it
// reads fine as MB; past it the MB figure grows to 4-5 digits ("14552 MB"),
// far harder to scan than "14.21 GB", which also matches the GB the Free and
// Quota figures beside it are shown in. Two decimals keep the count accurate.
export function fmtUsedStorage(usedMb: number = 0): string {
  if (usedMb >= 1024) return (usedMb / 1024).toFixed(2) + ' GB'
  return usedMb + ' MB'
}

export function fmtDur(seconds: number | null | undefined): string {
  if (!seconds) return ''
  const m = Math.floor(seconds / 60)
  const sec = Math.round(seconds % 60)
  return m ? `${m}m ${sec}s` : `${sec}s`
}
