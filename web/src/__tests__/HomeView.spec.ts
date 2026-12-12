// @vitest-environment jsdom
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from 'vitest'

import { ApiError, type Api, type ScoutResponse } from '../lib/api'
import { CAVEAT, SOURCES } from '../lib/copy'
import { ACCESS_KEY_STORAGE, setApi } from '../stores/scout'
import HomeView from '../views/HomeView.vue'
import { anExample, aResponse } from './fixtures'

const QUESTION = 'Flat, unforested land within 15 km of a lit area in Weld County'

type FakeApi = { [K in keyof Api]: Mock<Api[K]> }

function fakeApi(overrides: Partial<FakeApi> = {}): FakeApi {
  return {
    scout: vi.fn<Api['scout']>().mockRejectedValue(new Error('scout should not be called')),
    examples: vi.fn<Api['examples']>().mockResolvedValue([anExample()]),
    cells: vi.fn<Api['cells']>().mockResolvedValue({ type: 'FeatureCollection', features: [] }),
    cell: vi.fn<Api['cell']>().mockRejectedValue(new Error('cell should not be called')),
    health: vi.fn<Api['health']>().mockRejectedValue(new Error('health should not be called')),
    ...overrides,
  }
}

let pinia: Pinia
let previous: Api

function install(api: FakeApi): FakeApi {
  previous = setApi(api)
  return api
}

function expectCaveatAndAttributions(wrapper: VueWrapper): void {
  expect(wrapper.get('.caveat').text()).toBe(CAVEAT)
  const links = wrapper.findAll('.attribution a').map((a) => a.attributes('href'))
  for (const source of SOURCES) {
    expect(links).toContain(source.url)
    expect(links).toContain(source.licenseUrl)
  }
}

async function ask(wrapper: VueWrapper): Promise<void> {
  await wrapper.get('textarea').setValue(QUESTION)
  await wrapper.get('.question-box form').trigger('submit')
  await flushPromises()
}

async function mountHome() {
  const wrapper = mount(HomeView, { global: { plugins: [pinia] } })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  vi.stubEnv('VITE_MAPBOX_TOKEN', '')
  vi.stubEnv('VITE_LOGFIRE_URL', '')
  sessionStorage.clear()
})

afterEach(() => {
  setApi(previous)
  vi.unstubAllEnvs()
  vi.useRealTimers()
})

describe('HomeView', () => {
  it('opens an example at once, labelled as cached, without a live question', async () => {
    const api = install(fakeApi())
    const wrapper = await mountHome()

    const example = wrapper.get('button.example')
    expect(example.text()).toBe(anExample().question)
    await example.trigger('click')

    expect(wrapper.text()).toContain('Example answer (cached)')
    expect(wrapper.get('.summary').text()).toBe('One candidate.')
    expect(wrapper.findAll('.candidate-list li')).toHaveLength(1)
    expect(wrapper.get<HTMLTextAreaElement>('textarea').element.value).toBe(anExample().question)
    expect(api.scout).not.toHaveBeenCalled()
  })

  it('shows the spinner with elapsed seconds while a question runs, then the answer', async () => {
    vi.useFakeTimers()
    let resolve!: (r: ScoutResponse) => void
    const api = install(fakeApi({ scout: vi.fn<Api['scout']>(() => new Promise((r) => (resolve = r))) }))
    const wrapper = await mountHome()

    await wrapper.get('textarea').setValue(QUESTION)
    await wrapper.get('form').trigger('submit')

    expect(api.scout).toHaveBeenCalledWith(QUESTION, '')
    expect(wrapper.get('[role="status"]').text()).toContain('0 s')
    expect(wrapper.get<HTMLButtonElement>('button[type="submit"]').element.disabled).toBe(true)

    await vi.advanceTimersByTimeAsync(3_100)
    expect(wrapper.get('.elapsed').text()).toBe('3 s')

    resolve(aResponse())
    await flushPromises()

    expect(wrapper.find('.running').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Example answer (cached)')
    expect(wrapper.get('.candidate-list li').text()).toContain('454U_863L')
  })

  it('asks on Enter and not on Shift+Enter', async () => {
    const api = install(fakeApi({ scout: vi.fn<Api['scout']>().mockResolvedValue(aResponse()) }))
    const wrapper = await mountHome()
    const textarea = wrapper.get('textarea')
    await textarea.setValue(QUESTION)

    await textarea.trigger('keydown', { key: 'Enter', shiftKey: true })
    expect(api.scout).not.toHaveBeenCalled()

    await textarea.trigger('keydown', { key: 'Enter' })
    expect(api.scout).toHaveBeenCalledOnce()
  })

  it('keeps Ask disabled for a question under 10 characters', async () => {
    install(fakeApi())
    const wrapper = await mountHome()

    await wrapper.get('textarea').setValue('too short')

    expect(wrapper.get<HTMLButtonElement>('button[type="submit"]').element.disabled).toBe(true)
    expect(wrapper.get('#question-hint').text()).toBe('At least 10 characters.')
  })

  it('works without a Mapbox token, minus the map', async () => {
    const api = install(fakeApi())
    const wrapper = await mountHome()

    expect(wrapper.get('.unavailable').text()).toContain('Map unavailable')
    expect(wrapper.find('.basemap').exists()).toBe(false)
    expect(api.cells).not.toHaveBeenCalled() // no grid to fetch when there's no map to draw it
    expect(wrapper.findAll('button.example')).toHaveLength(1)
  })

  it('shows the rate-limit message, with the caveat, and keeps the examples usable', async () => {
    const message = "That's 5 live questions this hour from one address without an access key."
    const limited = new ApiError(
      429,
      message,
      { error: 'rate_limited', reason: null, message, steps: [], usage: null },
      3553,
    )
    install(fakeApi({ scout: vi.fn<Api['scout']>().mockRejectedValue(limited) }))
    const wrapper = await mountHome()

    await ask(wrapper)

    const alert = wrapper.get('[role="alert"]')
    expect(alert.text()).toContain('Hourly limit reached')
    expect(alert.text()).toContain(message)
    expect(alert.text()).toContain('You can ask again in 1 h.')
    expect(alert.text()).toContain('An access key raises the limit.')
    expectCaveatAndAttributions(wrapper)
    await wrapper.get('button.example').trigger('click')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('Example answer (cached)')
    expectCaveatAndAttributions(wrapper)
  })

  it('shows the steps and usage so far when a question stops at a cap', async () => {
    const answer = aResponse()
    const stopped = new ApiError(503, 'The question stopped at its requests cap before an answer was ready.', {
      error: 'budget_exceeded',
      reason: 'requests',
      message: 'The question stopped at its requests cap before an answer was ready.',
      steps: answer.steps,
      usage: answer.usage,
    })
    install(fakeApi({ scout: vi.fn<Api['scout']>().mockRejectedValue(stopped) }))
    const wrapper = await mountHome()

    await ask(wrapper)

    const alert = wrapper.get('[role="alert"]')
    expect(alert.get('.steps summary').text()).toBe('Steps: 1 tool call')
    expect(alert.text()).toContain('So far: $0.006 · 6.4 s · Haiku 5.5')
  })

  it('lists the steps, collapsed, and the usage line under an answer', async () => {
    install(fakeApi({ scout: vi.fn<Api['scout']>().mockResolvedValue(aResponse()) }))
    const wrapper = await mountHome()

    await ask(wrapper)

    const steps = wrapper.get('.results .steps')
    expect(steps.attributes('open')).toBeUndefined()
    expect(steps.get('summary').text()).toBe('Steps: 1 tool call')
    expect(steps.get('li .tool').text()).toBe('resolve_area')
    expect(steps.get('li .kept').text()).toBe('812 cells')
    expect(steps.get('li .input').text()).toBe('kind region · name eastern Colorado')
    expect(wrapper.get('.usage').text()).toBe('$0.006 · 6.4 s · Haiku 5.5')
  })

  it('marks a cached example\'s usage as the stored run\'s', async () => {
    install(fakeApi())
    const wrapper = await mountHome()
    await wrapper.get('button.example').trigger('click')

    expect(wrapper.get('.usage').text()).toBe('Stored run: $0.006 · 6.4 s · Haiku 5.5')
    expect(wrapper.find('.usage a').exists()).toBe(false)
  })

  it('keeps an access key for the tab and sends it with the question', async () => {
    const api = install(fakeApi({ scout: vi.fn<Api['scout']>().mockResolvedValue(aResponse()) }))
    const wrapper = await mountHome()

    await wrapper.get('.access-key input').setValue('ssk_test-key')
    await wrapper.get('.access-key form').trigger('submit')
    expect(sessionStorage.getItem(ACCESS_KEY_STORAGE)).toBe('ssk_test-key')
    expect(wrapper.get('.access-key').text()).toContain('An access key is set for this tab.')
    expect(wrapper.get('.access-key').text()).not.toContain('ssk_test-key')

    await ask(wrapper)
    expect(api.scout).toHaveBeenCalledWith(QUESTION, 'ssk_test-key')

    await wrapper.get('.access-key button').trigger('click')
    expect(sessionStorage.getItem(ACCESS_KEY_STORAGE)).toBeNull()
    expect(wrapper.find('.access-key input').exists()).toBe(true)
  })

  it('links a keyed live answer to its trace only when a Logfire project is set', async () => {
    vi.stubEnv('VITE_LOGFIRE_URL', 'https://logfire-us.pydantic.dev/someone/sitescout')
    sessionStorage.setItem(ACCESS_KEY_STORAGE, 'ssk_test-key')
    install(fakeApi({ scout: vi.fn<Api['scout']>().mockResolvedValue(aResponse()) }))
    const wrapper = await mountHome()

    await ask(wrapper)
    expect(wrapper.get('.usage a').attributes('href')).toBe(
      'https://logfire-us.pydantic.dev/someone/sitescout?q=trace_id%3D%270123456789abcdef0123456789abcdef%27',
    )

    await wrapper.get('.access-key button').trigger('click') // cleared after asking: the answer was still keyed
    expect(wrapper.find('.usage a').exists()).toBe(true)
  })

  it('shows no trace link to a visitor without a key', async () => {
    vi.stubEnv('VITE_LOGFIRE_URL', 'https://logfire-us.pydantic.dev/someone/sitescout')
    install(fakeApi({ scout: vi.fn<Api['scout']>().mockResolvedValue(aResponse()) }))
    const wrapper = await mountHome()

    await ask(wrapper)
    expect(wrapper.get('.usage').text()).toBe('$0.006 · 6.4 s · Haiku 5.5')
    expect(wrapper.find('.usage a').exists()).toBe(false)
  })

  it('reads the question first, then opens a candidate\'s card from the list', async () => {
    install(fakeApi())
    const wrapper = await mountHome()
    await wrapper.get('button.example').trigger('click')

    const [interpretation, summary, list] = ['.interpretation', '.summary', '.candidate-list'].map(
      (sel) => wrapper.get(sel).element,
    )
    expect(interpretation!.compareDocumentPosition(summary!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(summary!.compareDocumentPosition(list!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(wrapper.find('.evidence-card').exists()).toBe(false)

    await wrapper.get('.candidate-list li button').trigger('click')
    expect(wrapper.get('.evidence-card h2').text()).toBe('Candidate 1: Example County')
    await wrapper.get('.evidence-card button.close').trigger('click')
    expect(wrapper.find('.evidence-card').exists()).toBe(false)
  })

  it('shows the caveat and every attribution before and after an answer', async () => {
    install(fakeApi({ scout: vi.fn<Api['scout']>().mockResolvedValue(aResponse()) }))
    const wrapper = await mountHome()

    expectCaveatAndAttributions(wrapper)
    await wrapper.get('button.example').trigger('click')
    expectCaveatAndAttributions(wrapper)
    await ask(wrapper)
    expectCaveatAndAttributions(wrapper)
  })
})
