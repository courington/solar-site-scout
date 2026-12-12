// Units, rounding and wording for everything the page shows. Pure: no Vue, no I/O.
// Metric throughout, because the data is metric (SPEC.md, Frontend Behavior); an imperial toggle is deferred.

import type { RankTerm, Season, Step, Usage } from './api'

export const NO_DATA = 'no data'

const LOCALE = 'en-US'

function number(value: number, maxDigits: number, minDigits = 0): string {
  const text = new Intl.NumberFormat(LOCALE, {
    minimumFractionDigits: minDigits,
    maximumFractionDigits: maxDigits,
  }).format(value)
  return text === '-0' ? '0' : text
}

function missing(value: number | null | undefined): value is null | undefined {
  return value === null || value === undefined || !Number.isFinite(value)
}

/** Distance: one decimal under 10 km ("3.2 km"), whole kilometres above ("15 km"). */
export function km(value: number | null | undefined): string {
  if (missing(value)) return NO_DATA
  return `${number(value, Math.abs(value) < 10 ? 1 : 0)} km`
}

/** Elevation, whole metres with a thousands separator ("1,650 m"). */
export function m(value: number | null | undefined): string {
  if (missing(value)) return NO_DATA
  return `${number(value, 0)} m`
}

/** Slope, one decimal ("1.9°"). */
export function deg(value: number | null | undefined): string {
  if (missing(value)) return NO_DATA
  return `${number(value, 1)}°`
}

/**
 * A 0–1 fraction as a whole percentage ("94%"). A share above zero that would round to 0%
 * reads "<1%", and one below 100% that would round up reads ">99%", so neither looks absolute.
 */
export function percent(fraction: number | null | undefined): string {
  if (missing(fraction)) return NO_DATA
  const pct = fraction * 100
  if (pct > 0 && pct < 0.5) return '<1%'
  if (pct < 100 && pct >= 99.5) return '>99%'
  return `${number(pct, 0)}%`
}

/**
 * Cost in US dollars. Under a dollar, two significant figures ("$0.0025", "$0.006", "$0.03"),
 * because a question costs fractions of a cent; from a dollar up, cents ("$3.00").
 */
export function cost(usd: number | null | undefined): string {
  if (missing(usd)) return 'cost unknown'
  if (usd === 0) return '$0'
  if (Math.abs(usd) >= 1) return `$${number(usd, 2, 2)}`
  const digits = Math.max(2, 1 - Math.floor(Math.log10(Math.abs(usd))))
  return `$${number(Number(usd.toPrecision(2)), digits, digits === 2 ? 2 : 0)}`
}

/** A duration given in milliseconds: one decimal under a minute ("6.4 s"), then "1 min 5 s". */
export function seconds(ms: number | null | undefined): string {
  if (missing(ms)) return NO_DATA
  const s = ms / 1000
  if (s < 59.95) return `${number(s, 1, 1)} s`
  const whole = Math.round(s)
  const min = Math.floor(whole / 60)
  const rest = whole % 60
  return rest === 0 ? `${min} min` : `${min} min ${rest} s`
}

/** Whole seconds for the running spinner ("12 s"). */
export function elapsed(ms: number): string {
  return `${Math.max(0, Math.floor(ms / 1000))} s`
}

/** A rank score, two decimals ("0.87"); a cell that was described but not ranked has none. */
export function score(value: number | null | undefined): string {
  if (missing(value)) return 'not ranked'
  return number(value, 2, 2)
}

/**
 * A model id as people say it: "anthropic:claude-haiku-5-5" reads "Haiku 5.5".
 * Ids that don't follow Anthropic's family-version pattern are shown without the provider prefix.
 */
export function modelName(id: string): string {
  const bare = id.includes(':') ? id.slice(id.indexOf(':') + 1) : id
  const match = /^claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?$/.exec(bare)
  if (!match) return bare
  const [, family = '', major = '', minor] = match
  const name = family.charAt(0).toUpperCase() + family.slice(1)
  return minor === undefined ? `${name} ${major}` : `${name} ${major}.${minor}`
}

/** The usage line under an answer: "$0.006 · 6.4 s · Haiku 5.5". */
export function usageLine(usage: Usage): string {
  return [cost(usage.cost_usd), seconds(usage.latency_ms), modelName(usage.model)].join(' · ')
}

/** Nighttime radiance, two decimals ("0.62 nW/cm²/sr"). */
export function radiance(value: number | null | undefined): string {
  if (missing(value)) return NO_DATA
  return `${number(value, 2)} nW/cm²/sr`
}

/** NDVI or a cosine similarity, two decimals with a true minus sign ("0.21", "−0.02"). */
export function index(value: number | null | undefined): string {
  if (missing(value)) return NO_DATA
  return number(value, 2, 2).replace('-', '−')
}

/** A cell's center ("38.90° N, 103.40° W"). */
export function latLon(lat: number, lon: number): string {
  const ns = lat >= 0 ? 'N' : 'S'
  const ew = lon >= 0 ? 'E' : 'W'
  return `${number(Math.abs(lat), 2, 2)}° ${ns}, ${number(Math.abs(lon), 2, 2)}° ${ew}`
}

/** An imagery date with its season ("2023-06-14, summer"). */
export function imagery(date: string, season: Season): string {
  return `${date}, ${season}`
}

const TERM_LABELS: Record<RankTerm, string> = {
  flatness: 'Flatness',
  low_vegetation: 'Low vegetation',
  near_development: 'Near a lit area',
  south_facing: 'South-facing',
  similarity: 'Similarity',
}

/** A rank term's name as the evidence card shows it. */
export function termLabel(term: RankTerm): string {
  return TERM_LABELS[term]
}

/** A Retry-After wait as people say it: "45 s", "12 min", "3 h 5 min". Rounded up, so it's never too soon. */
export function wait(seconds: number): string {
  const s = Math.max(1, Math.ceil(seconds))
  if (s < 60) return `${s} s`
  const min = Math.ceil(s / 60)
  if (min < 60) return `${min} min`
  const h = Math.floor(min / 60)
  const rest = min % 60
  return rest === 0 ? `${h} h` : `${h} h ${rest} min`
}

function inputValue(value: unknown): string {
  if (typeof value === 'number') return number(value, 3).replace('-', '−')
  if (typeof value === 'string') return value
  if (Array.isArray(value)) return value.map(inputValue).join(', ')
  if (value !== null && typeof value === 'object') {
    return Object.entries(value)
      .map(([k, v]) => `${k} ${inputValue(v)}`)
      .join(', ')
  }
  return String(value)
}

/** A tool call's inputs as one line: "cell_set_id s1 · max_slope_p90_deg 5 · min_flat_fraction 0.6". */
export function stepInput(input: Record<string, unknown>): string {
  const parts = Object.entries(input)
    .filter(([, v]) => v !== null && v !== undefined)
    .map(([k, v]) => `${k} ${inputValue(v)}`)
  return parts.length > 0 ? parts.join(' · ') : 'no inputs'
}

/** A tool call's time: whole milliseconds under a second ("27 ms"), then as `seconds` gives it. */
export function stepTime(ms: number): string {
  if (!Number.isFinite(ms)) return NO_DATA
  return ms < 999.5 ? `${Math.round(ms)} ms` : seconds(ms)
}

/** How many cells a tool call kept ("817 cells", "1 cell"); empty for a call that returns no cells. */
export function stepResult(step: Step): string {
  if (step.result_count === null) return ''
  return step.result_count === 1 ? '1 cell' : `${number(step.result_count, 0)} cells`
}
