// The backend's HTTP API, typed from its Pydantic models (api/sitescout/models.py and api.py).
// SPEC.md, API Contract. The contract was frozen in Task 19: a change there needs a change here.

export type Season = 'winter' | 'spring' | 'summer' | 'autumn'
export type RankTerm = 'flatness' | 'low_vegetation' | 'near_development' | 'south_facing' | 'similarity'

export interface TerrainEvidence {
  slope_mean_deg: number | null
  slope_p90_deg: number | null
  flat_fraction: number | null
  south_fraction: number | null
  elevation_mean_m: number | null
}

export interface DevelopmentEvidence {
  dev_distance_km: number | null
  radiance_mean: number | null // nW/cm²/sr, the VIIRS annual median for viirs_year
  lit_fraction: number | null
  viirs_year: number
}

export interface VegetationEvidence {
  ndvi_median: number | null
  dense_veg_fraction: number | null
  clear_fraction: number
  imagery_date: string // ISO date of the Sentinel-2 acquisition
  imagery_season: Season
  snow_risk: boolean
}

export interface SimilarityEvidence {
  reference: string
  score: number // cosine, -1..1
  fragment_id: string
  fragment_imagery_date: string
  fragment_imagery_season: Season
}

export interface CellEvidence {
  cell_id: string
  lat: number
  lon: number
  county: string | null
  terrain: TerrainEvidence
  development: DevelopmentEvidence
  vegetation: VegetationEvidence
  similarity: SimilarityEvidence | null
}

export interface Interpretation {
  area: string
  constraints: string[]
  not_evaluated: string[]
}

export interface Candidate {
  rank: number // 1 = best
  cell_id: string
  score: number | null // null for a cell only describe_cells returned
  terms: Partial<Record<RankTerm, number>> // the score's 0-1 terms; empty when there's no score
  reasoning: string
  evidence: CellEvidence
}

export interface SiteScoutAnswer {
  interpretation: Interpretation
  candidates: Candidate[]
  summary: string
  caveats: string[]
}

export interface Step {
  tool: string
  input: Record<string, unknown>
  result_count: number | null
  ms: number
  error: string | null
}

export interface Usage {
  model: string
  requests: number
  input_tokens: number
  output_tokens: number
  cost_usd: number | null // null when the model has no published price
  latency_ms: number
}

export interface DataSources {
  dem: string
  viirs_years: string
  s2l2a: string
  siglip: string
}

export interface ScoutResponse {
  answer: SiteScoutAnswer
  steps: Step[]
  usage: Usage
  data: DataSources
  cached: boolean
  trace_id: string | null
}

export interface Example {
  question: string
  response: ScoutResponse
}

export interface GeoJSONPolygon {
  type: 'Polygon'
  coordinates: [number, number][][] // rings of [lon, lat]
}

export interface CellResponse extends CellEvidence {
  footprint: GeoJSONPolygon
}

export interface CellFeatureCollection {
  type: 'FeatureCollection'
  features: {
    type: 'Feature'
    geometry: GeoJSONPolygon
    properties: { cell_id: string }
  }[]
}

export interface Health {
  status: string
  model: string
  thinking: string | null
  data: DataSources
  manifest: Record<string, unknown>
}

export type ErrorCode =
  | 'budget_exceeded'
  | 'provider_error'
  | 'model_error'
  | 'invalid_access_key'
  | 'rate_limited'
  | 'daily_cap_reached'
  | 'limits_unavailable'

export interface ErrorResponse {
  error: ErrorCode
  reason: string | null
  message: string
  steps: Step[]
  usage: Usage | null
}

export const QUESTION_MIN_CHARS = 10
export const QUESTION_MAX_CHARS = 500
export const ACCESS_KEY_HEADER = 'X-Access-Key'

/** A request that got no usable answer: an HTTP error, or no response at all (`status` 0). */
export class ApiError extends Error {
  readonly status: number
  readonly body: ErrorResponse | null // the backend's ErrorResponse, when it sent one
  readonly retryAfterS: number | null // from Retry-After on a 429 or 503

  constructor(status: number, message: string, body: ErrorResponse | null = null, retryAfterS: number | null = null) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.body = body
    this.retryAfterS = retryAfterS
  }

  get code(): ErrorCode | null {
    return this.body?.error ?? null
  }
}

export interface ApiOptions {
  baseUrl: string // no trailing slash needed; empty means the page's own origin
  fetch?: typeof fetch // defaults to the global fetch, looked up on each call
}

export interface Api {
  scout(question: string, accessKey?: string | null): Promise<ScoutResponse>
  examples(): Promise<Example[]>
  cells(): Promise<CellFeatureCollection>
  cell(cellId: string): Promise<CellResponse>
  health(): Promise<Health>
}

export function createApi(options: ApiOptions): Api {
  const base = options.baseUrl.replace(/\/+$/, '')

  async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const fetcher = options.fetch ?? globalThis.fetch
    let response: Response
    try {
      response = await fetcher(`${base}${path}`, init)
    } catch {
      throw new ApiError(0, 'The sitescout server could not be reached.')
    }
    if (response.ok) return (await response.json()) as T
    throw await errorFrom(response)
  }

  return {
    scout(question, accessKey) {
      const headers: Record<string, string> = { 'Content-Type': 'application/json' }
      const key = accessKey?.trim()
      if (key) headers[ACCESS_KEY_HEADER] = key
      return request<ScoutResponse>('/scout', {
        method: 'POST',
        headers,
        body: JSON.stringify({ question }),
      })
    },
    examples: () => request<Example[]>('/examples'),
    cells: () => request<CellFeatureCollection>('/cells.geojson'),
    cell: (cellId) => request<CellResponse>(`/cells/${encodeURIComponent(cellId)}`),
    health: () => request<Health>('/health'),
  }
}

async function errorFrom(response: Response): Promise<ApiError> {
  const retryAfterS = parseRetryAfter(response.headers.get('Retry-After'))
  let payload: unknown = null
  try {
    payload = await response.json()
  } catch {
    // not JSON: a proxy or platform error page
  }
  if (isErrorResponse(payload)) {
    return new ApiError(response.status, payload.message, payload, retryAfterS)
  }
  // FastAPI's own errors (422, 404) carry `detail` instead of an ErrorResponse.
  const detail = (payload as { detail?: unknown } | null)?.detail
  const message = typeof detail === 'string' ? detail : `The server answered ${response.status}.`
  return new ApiError(response.status, message, null, retryAfterS)
}

function isErrorResponse(value: unknown): value is ErrorResponse {
  return (
    typeof value === 'object' &&
    value !== null &&
    typeof (value as ErrorResponse).error === 'string' &&
    typeof (value as ErrorResponse).message === 'string'
  )
}

/** Retry-After in whole seconds; the backend sends delta-seconds, never a date. */
export function parseRetryAfter(value: string | null): number | null {
  if (value === null || !/^\d+$/.test(value.trim())) return null
  return Number(value.trim())
}

export const api = createApi({ baseUrl: import.meta.env.VITE_API_URL ?? '' })
