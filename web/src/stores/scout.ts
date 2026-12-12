// useScoutStore: the page's one store (SPEC.md, Frontend Behavior). It holds the question, the answer
// on show (live or a cached example), the examples, the access key and which cell is selected or hovered.
// The access key lives in sessionStorage, so it lasts for the tab and goes when the tab closes.

import { defineStore } from 'pinia'
import { computed, ref, shallowRef } from 'vue'

import {
  ApiError,
  QUESTION_MAX_CHARS,
  QUESTION_MIN_CHARS,
  api as defaultApi,
  type Api,
  type Candidate,
  type CellEvidence,
  type CellFeatureCollection,
  type CellResponse,
  type Example,
  type ScoutResponse,
} from '../lib/api'

export type Status = 'idle' | 'running' | 'done' | 'error'

export const ACCESS_KEY_STORAGE = 'sitescout.accessKey'

/** The tab's sessionStorage, or null where there is none or it refuses (a sandboxed frame, some private modes). */
function tabStorage(): Storage | null {
  try {
    return globalThis.sessionStorage ?? null
  } catch {
    return null
  }
}

function storedAccessKey(): string {
  try {
    return tabStorage()?.getItem(ACCESS_KEY_STORAGE)?.trim() ?? ''
  } catch {
    return ''
  }
}

function storeAccessKey(key: string): void {
  try {
    const storage = tabStorage()
    if (key) storage?.setItem(ACCESS_KEY_STORAGE, key)
    else storage?.removeItem(ACCESS_KEY_STORAGE)
  } catch {
    // Storage full or refused: the key still works in memory for this page.
  }
}

let client: Api = defaultApi

/** Swap the API client, for tests. Returns the one it replaced. */
export function setApi(next: Api): Api {
  const previous = client
  client = next
  return previous
}

export const useScoutStore = defineStore('scout', () => {
  const question = ref('')
  const status = ref<Status>('idle')
  const response = shallowRef<ScoutResponse | null>(null)
  const error = shallowRef<ApiError | null>(null)
  const startedAt = ref<number | null>(null) // Date.now() when a live question was sent
  const examples = shallowRef<Example[]>([])
  const examplesError = shallowRef<ApiError | null>(null)
  const cellGrid = shallowRef<CellFeatureCollection | null>(null) // every cell's footprint, for the map
  const cellGridError = shallowRef<ApiError | null>(null)
  const accessKey = ref(storedAccessKey())
  const askedWithKey = ref(false) // whether the live answer on show was asked with an access key
  const selectedCellId = ref<string | null>(null)
  const inspected = shallowRef<CellResponse | null>(null) // a cell opened from the map that isn't a candidate
  const inspectedError = shallowRef<ApiError | null>(null)
  const hoveredCellId = ref<string | null>(null)

  // Each answer shown gets a new number, so a live answer that arrives after an example was
  // picked doesn't replace it.
  let generation = 0
  let selection = 0 // the same for cell lookups: only the latest click's cell is shown

  const trimmed = computed(() => question.value.trim())
  const questionTooShort = computed(() => trimmed.value.length < QUESTION_MIN_CHARS)
  const questionTooLong = computed(() => trimmed.value.length > QUESTION_MAX_CHARS)
  const canAsk = computed(() => status.value !== 'running' && !questionTooShort.value && !questionTooLong.value)
  const candidates = computed<Candidate[]>(() => response.value?.answer.candidates ?? [])
  const isCached = computed(() => response.value?.cached === true)
  const hasAccessKey = computed(() => accessKey.value.trim() !== '')
  const selectedCandidate = computed(
    () => candidates.value.find((c) => c.cell_id === selectedCellId.value) ?? null,
  )
  /** The evidence the card shows: the selected candidate's, or the looked-up cell's. */
  const selectedEvidence = computed<CellEvidence | null>(
    () => selectedCandidate.value?.evidence ?? inspected.value ?? null,
  )

  function reset(): void {
    generation += 1
    response.value = null
    error.value = null
    startedAt.value = null
    selection += 1
    selectedCellId.value = null
    hoveredCellId.value = null
    inspected.value = null
    inspectedError.value = null
    askedWithKey.value = false
  }

  async function loadExamples(): Promise<void> {
    try {
      examples.value = await client.examples()
      examplesError.value = null
    } catch (e) {
      examplesError.value = asApiError(e)
    }
  }

  /** Fetch the cell grid once; the map calls this only when it can draw. */
  async function loadCellGrid(): Promise<void> {
    if (cellGrid.value) return
    try {
      cellGrid.value = await client.cells()
      cellGridError.value = null
    } catch (e) {
      cellGridError.value = asApiError(e)
    }
  }

  /** Show a stored example answer at once: no request, no cost. */
  function showExample(example: Example): void {
    reset()
    question.value = example.question
    response.value = example.response
    status.value = 'done'
  }

  /** Ask the current question live. Ignored while a question is running or when it's too short or long. */
  async function ask(): Promise<void> {
    if (!canAsk.value) return
    reset()
    const mine = generation
    status.value = 'running'
    startedAt.value = Date.now()
    askedWithKey.value = hasAccessKey.value
    try {
      const answer = await client.scout(trimmed.value, accessKey.value)
      if (mine !== generation) return
      response.value = answer
      status.value = 'done'
    } catch (e) {
      if (mine !== generation) return
      error.value = asApiError(e)
      status.value = 'error'
    } finally {
      if (mine === generation) startedAt.value = null
    }
  }

  /** Set the access key for this tab; an empty or blank key clears it. */
  function setAccessKey(key: string): void {
    accessKey.value = key.trim()
    storeAccessKey(accessKey.value)
  }

  /** Open a cell's evidence card. A candidate's evidence is in the answer; any other cell is looked up. */
  async function selectCell(cellId: string | null): Promise<void> {
    const mine = ++selection
    selectedCellId.value = cellId
    inspected.value = null
    inspectedError.value = null
    if (cellId === null || candidates.value.some((c) => c.cell_id === cellId)) return
    try {
      const cell = await client.cell(cellId)
      if (mine === selection) inspected.value = cell
    } catch (e) {
      if (mine === selection) inspectedError.value = asApiError(e)
    }
  }

  function hoverCell(cellId: string | null): void {
    hoveredCellId.value = cellId
  }

  return {
    question,
    status,
    response,
    error,
    startedAt,
    examples,
    examplesError,
    cellGrid,
    cellGridError,
    accessKey,
    askedWithKey,
    selectedCellId,
    hoveredCellId,
    inspected,
    inspectedError,
    questionTooShort,
    questionTooLong,
    canAsk,
    candidates,
    isCached,
    hasAccessKey,
    selectedCandidate,
    selectedEvidence,
    loadExamples,
    loadCellGrid,
    showExample,
    ask,
    setAccessKey,
    selectCell,
    hoverCell,
  }
})

function asApiError(e: unknown): ApiError {
  if (e instanceof ApiError) return e
  return new ApiError(0, e instanceof Error ? e.message : 'Something went wrong.')
}
