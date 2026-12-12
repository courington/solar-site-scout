import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ACCESS_KEY_HEADER, ApiError, createApi, parseRetryAfter, type Api } from '../lib/api'
import { ACCESS_KEY_STORAGE, setApi, useScoutStore } from '../stores/scout'
import { anExample, aResponse } from './fixtures'

const QUESTION = 'Flat, unforested land within 15 km of a lit area in Weld County'

type FetchMock = ReturnType<typeof vi.fn<typeof fetch>>

function json(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  })
}

function sentHeaders(fetchMock: FetchMock, call = 0): Headers {
  const init = fetchMock.mock.calls[call]?.[1]
  return new Headers(init?.headers)
}

let fetchMock: FetchMock
let previous: Api

beforeEach(() => {
  vi.stubGlobal('sessionStorage', memoryStorage()) // each test is a fresh tab
  setActivePinia(createPinia())
  fetchMock = vi.fn<typeof fetch>()
  previous = setApi(createApi({ baseUrl: 'http://api.test/', fetch: fetchMock }))
})

afterEach(() => {
  setApi(previous)
  vi.unstubAllGlobals()
})

describe('the access key', () => {
  it('is not sent when none is set', async () => {
    fetchMock.mockResolvedValueOnce(json(aResponse()))
    const store = useScoutStore()
    store.question = QUESTION

    await store.ask()

    expect(fetchMock).toHaveBeenCalledOnce()
    const [url, init] = fetchMock.mock.calls[0]!
    expect(url).toBe('http://api.test/scout')
    expect(init?.method).toBe('POST')
    expect(JSON.parse(init?.body as string)).toEqual({ question: QUESTION })
    expect(sentHeaders(fetchMock).has(ACCESS_KEY_HEADER)).toBe(false)
  })

  it('is not sent when it is only whitespace', async () => {
    fetchMock.mockResolvedValueOnce(json(aResponse()))
    const store = useScoutStore()
    store.question = QUESTION
    store.setAccessKey('   ')

    await store.ask()

    expect(store.hasAccessKey).toBe(false)
    expect(sentHeaders(fetchMock).has(ACCESS_KEY_HEADER)).toBe(false)
  })

  it('is sent, trimmed, as X-Access-Key once it is set', async () => {
    fetchMock.mockResolvedValue(json(aResponse()))
    const store = useScoutStore()
    store.question = QUESTION
    store.setAccessKey('  ssk_test-key  ')

    await store.ask()

    expect(store.hasAccessKey).toBe(true)
    expect(sentHeaders(fetchMock).get(ACCESS_KEY_HEADER)).toBe('ssk_test-key')

    store.setAccessKey('')
    await store.ask()
    expect(sentHeaders(fetchMock, 1).has(ACCESS_KEY_HEADER)).toBe(false)
  })

  it('is never sent with the examples', async () => {
    fetchMock.mockResolvedValueOnce(json([anExample()]))
    const store = useScoutStore()
    store.setAccessKey('ssk_test-key')

    await store.loadExamples()

    expect(fetchMock.mock.calls[0]![0]).toBe('http://api.test/examples')
    expect(sentHeaders(fetchMock).has(ACCESS_KEY_HEADER)).toBe(false)
  })
})

describe('asking a question', () => {
  it('runs, then shows the live answer', async () => {
    const response = aResponse()
    let resolve!: (r: Response) => void
    fetchMock.mockReturnValueOnce(new Promise((r) => (resolve = r)))
    const store = useScoutStore()
    store.question = `  ${QUESTION}  `

    const pending = store.ask()
    expect(store.status).toBe('running')
    expect(store.startedAt).not.toBeNull()
    expect(store.canAsk).toBe(false)

    resolve(json(response))
    await pending

    expect(store.status).toBe('done')
    expect(store.startedAt).toBeNull()
    expect(store.isCached).toBe(false)
    expect(store.candidates.map((c) => c.cell_id)).toEqual(['454U_863L'])
    expect(JSON.parse(fetchMock.mock.calls[0]![1]?.body as string)).toEqual({ question: QUESTION })
  })

  it('does not send a question that is too short or too long', async () => {
    const store = useScoutStore()
    store.question = 'too short'
    expect(store.questionTooShort).toBe(true)
    await store.ask()

    store.question = 'x'.repeat(501)
    expect(store.questionTooLong).toBe(true)
    await store.ask()

    expect(fetchMock).not.toHaveBeenCalled()
    expect(store.status).toBe('idle')
  })

  it('keeps the rate-limit error and its wait, and the examples stay usable', async () => {
    fetchMock
      .mockResolvedValueOnce(json([anExample()]))
      .mockResolvedValueOnce(
        json(
          { error: 'rate_limited', reason: null, message: 'Five questions an hour without an access key.', steps: [], usage: null },
          429,
          { 'Retry-After': '3553' },
        ),
      )
    const store = useScoutStore()
    await store.loadExamples()
    store.question = QUESTION

    await store.ask()

    expect(store.status).toBe('error')
    expect(store.error).toBeInstanceOf(ApiError)
    expect(store.error?.status).toBe(429)
    expect(store.error?.code).toBe('rate_limited')
    expect(store.error?.retryAfterS).toBe(3553)
    expect(store.error?.message).toBe('Five questions an hour without an access key.')

    store.showExample(store.examples[0]!)
    expect(store.status).toBe('done')
    expect(store.error).toBeNull()
    expect(store.isCached).toBe(true)
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('reads FastAPI’s own error detail, and names an unreachable server', async () => {
    fetchMock
      .mockResolvedValueOnce(json({ detail: 'Not Found' }, 404))
      .mockRejectedValueOnce(new TypeError('fetch failed'))
    const store = useScoutStore()
    store.question = QUESTION

    await store.ask()
    expect(store.error?.status).toBe(404)
    expect(store.error?.code).toBeNull()
    expect(store.error?.message).toBe('Not Found')

    await store.ask()
    expect(store.error?.status).toBe(0)
    expect(store.error?.message).toBe('The sitescout server could not be reached.')
  })

  it('drops a live answer that arrives after an example was picked', async () => {
    let resolve!: (r: Response) => void
    fetchMock.mockReturnValueOnce(new Promise((r) => (resolve = r)))
    const store = useScoutStore()
    store.question = QUESTION
    const example = anExample()

    const pending = store.ask()
    store.showExample(example)
    resolve(json(aResponse({ cell_id: '452U_881L' })))
    await pending

    expect(store.status).toBe('done')
    expect(store.question).toBe(example.question)
    expect(store.isCached).toBe(true)
    expect(store.candidates.map((c) => c.cell_id)).toEqual(['454U_863L'])
  })
})

describe('examples', () => {
  it('shows a stored answer at once, without a request', async () => {
    const store = useScoutStore()

    store.showExample(anExample())
    await store.selectCell('454U_863L')
    expect(store.selectedCandidate?.rank).toBe(1)
    expect(store.selectedEvidence?.cell_id).toBe('454U_863L')

    store.showExample(anExample())
    expect(fetchMock).not.toHaveBeenCalled()
    expect(store.status).toBe('done')
    expect(store.isCached).toBe(true)
    expect(store.selectedCellId).toBeNull()
  })

  it('records a failure to load them', async () => {
    fetchMock.mockResolvedValueOnce(new Response('upstream error', { status: 502 }))
    const store = useScoutStore()

    await store.loadExamples()

    expect(store.examples).toEqual([])
    expect(store.examplesError?.status).toBe(502)
    expect(store.examplesError?.message).toBe('The server answered 502.')
  })
})

describe('selecting a cell', () => {
  it('looks up a cell that is not a candidate, and keeps only the latest click', async () => {
    const other = { ...aResponse().answer.candidates[0]!.evidence, cell_id: '450U_899L' }
    let resolveFirst!: (r: Response) => void
    fetchMock
      .mockReturnValueOnce(new Promise((r) => (resolveFirst = r)))
      .mockResolvedValueOnce(json({ ...other, footprint: { type: 'Polygon', coordinates: [] } }))
    const store = useScoutStore()
    store.showExample(anExample())

    const first = store.selectCell('999U_999L')
    await store.selectCell('450U_899L')
    resolveFirst(json({ ...other, cell_id: '999U_999L', footprint: { type: 'Polygon', coordinates: [] } }))
    await first

    expect(fetchMock.mock.calls.map((c) => c[0])).toEqual([
      'http://api.test/cells/999U_999L',
      'http://api.test/cells/450U_899L',
    ])
    expect(store.selectedCandidate).toBeNull()
    expect(store.selectedEvidence?.cell_id).toBe('450U_899L')
  })

  it('records a failed lookup', async () => {
    fetchMock.mockResolvedValueOnce(json({ detail: 'Cell 000U_000L is not in the store.' }, 404))
    const store = useScoutStore()

    await store.selectCell('000U_000L')

    expect(store.selectedEvidence).toBeNull()
    expect(store.inspectedError?.message).toBe('Cell 000U_000L is not in the store.')
  })
})

describe('parseRetryAfter', () => {
  it('reads delta-seconds and ignores anything else', () => {
    expect(parseRetryAfter('3553')).toBe(3553)
    expect(parseRetryAfter(' 60 ')).toBe(60)
    expect(parseRetryAfter(null)).toBeNull()
    expect(parseRetryAfter('Wed, 21 Oct 2026 07:28:00 GMT')).toBeNull()
    expect(parseRetryAfter('-1')).toBeNull()
  })
})

/** An in-memory sessionStorage, as one browser tab has. */
function memoryStorage(): Storage {
  const items = new Map<string, string>()
  return {
    get length() {
      return items.size
    },
    clear: () => items.clear(),
    getItem: (k) => items.get(k) ?? null,
    key: (i) => [...items.keys()][i] ?? null,
    removeItem: (k) => void items.delete(k),
    setItem: (k, v) => void items.set(k, String(v)),
  }
}

describe('the access key in the tab session', () => {
  let storage: Storage

  beforeEach(() => {
    storage = memoryStorage()
    vi.stubGlobal('sessionStorage', storage)
  })

  it('is kept in sessionStorage and read back by a new page in the same tab', async () => {
    useScoutStore().setAccessKey('  ssk_test-key  ')
    expect(storage.getItem(ACCESS_KEY_STORAGE)).toBe('ssk_test-key')

    setActivePinia(createPinia()) // a reload: a fresh store, the same tab
    const store = useScoutStore()
    expect(store.hasAccessKey).toBe(true)

    fetchMock.mockResolvedValueOnce(json(aResponse()))
    store.question = QUESTION
    await store.ask()
    expect(sentHeaders(fetchMock).get(ACCESS_KEY_HEADER)).toBe('ssk_test-key')
    expect(store.askedWithKey).toBe(true)
  })

  it('is removed when cleared', () => {
    const store = useScoutStore()
    store.setAccessKey('ssk_test-key')
    store.setAccessKey('')

    expect(storage.getItem(ACCESS_KEY_STORAGE)).toBeNull()
    setActivePinia(createPinia())
    expect(useScoutStore().hasAccessKey).toBe(false)
  })

  it('is never put in localStorage', () => {
    const local = memoryStorage()
    vi.stubGlobal('localStorage', local)
    useScoutStore().setAccessKey('ssk_test-key')
    expect(local.length).toBe(0)
  })

  it('still works for the page when storage refuses it', async () => {
    vi.stubGlobal('sessionStorage', {
      ...memoryStorage(),
      getItem: () => {
        throw new DOMException('denied', 'SecurityError')
      },
      setItem: () => {
        throw new DOMException('full', 'QuotaExceededError')
      },
    })
    const store = useScoutStore()
    expect(store.hasAccessKey).toBe(false)

    store.setAccessKey('ssk_test-key')
    fetchMock.mockResolvedValueOnce(json(aResponse()))
    store.question = QUESTION
    await store.ask()
    expect(sentHeaders(fetchMock).get(ACCESS_KEY_HEADER)).toBe('ssk_test-key')
  })

  it('marks an answer asked without a key, and an example, as not keyed', async () => {
    const store = useScoutStore()
    fetchMock.mockResolvedValueOnce(json(aResponse()))
    store.question = QUESTION
    await store.ask()
    expect(store.askedWithKey).toBe(false)

    store.setAccessKey('ssk_test-key')
    fetchMock.mockResolvedValueOnce(json(aResponse()))
    await store.ask()
    expect(store.askedWithKey).toBe(true)
    store.showExample(anExample())
    expect(store.askedWithKey).toBe(false)
  })
})

describe('a rate-limited question', () => {
  it('keeps the code and the wait, and leaves the examples usable', async () => {
    fetchMock
      .mockResolvedValueOnce(json([anExample()]))
      .mockResolvedValueOnce(
        json({ error: 'rate_limited', reason: null, message: "That's 5 live questions this hour.", steps: [], usage: null }, 429, {
          'Retry-After': '720',
        }),
      )
    const store = useScoutStore()
    await store.loadExamples()
    store.question = QUESTION

    await store.ask()

    expect(store.status).toBe('error')
    expect(store.error?.code).toBe('rate_limited')
    expect(store.error?.retryAfterS).toBe(720)
    expect(store.examples).toHaveLength(1)
    store.showExample(store.examples[0]!)
    expect(store.status).toBe('done')
    expect(store.error).toBeNull()
    expect(store.isCached).toBe(true)
  })
})
