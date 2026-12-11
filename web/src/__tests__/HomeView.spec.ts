// @vitest-environment jsdom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from 'vitest'

import { ApiError, type Api, type ScoutResponse } from '../lib/api'
import { CAVEAT, SOURCES } from '../lib/copy'
import { setApi } from '../stores/scout'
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

async function mountHome() {
  const wrapper = mount(HomeView, { global: { plugins: [pinia] } })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  vi.stubEnv('VITE_MAPBOX_TOKEN', '')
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

  it('shows the error and keeps the examples usable', async () => {
    const limited = new ApiError(429, 'Five questions an hour without an access key.', null, 3553)
    install(fakeApi({ scout: vi.fn<Api['scout']>().mockRejectedValue(limited) }))
    const wrapper = await mountHome()

    await wrapper.get('textarea').setValue(QUESTION)
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toBe('Five questions an hour without an access key.')
    await wrapper.get('button.example').trigger('click')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('Example answer (cached)')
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
    install(fakeApi())
    const wrapper = await mountHome()

    const check = () => {
      expect(wrapper.get('.caveat').text()).toBe(CAVEAT)
      const links = wrapper.findAll('.attribution a').map((a) => a.attributes('href'))
      for (const source of SOURCES) {
        expect(links).toContain(source.url)
        expect(links).toContain(source.licenseUrl)
      }
    }
    check()
    await wrapper.get('button.example').trigger('click')
    check()
  })
})
