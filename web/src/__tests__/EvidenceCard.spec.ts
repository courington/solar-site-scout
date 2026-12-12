// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'

import AccessKeySource from '../components/AccessKey.vue?raw'
import CandidateListSource from '../components/CandidateList.vue?raw'
import ErrorNoticeSource from '../components/ErrorNotice.vue?raw'
import CandidateList from '../components/CandidateList.vue'
import EvidenceCardSource from '../components/EvidenceCard.vue?raw'
import EvidenceCard from '../components/EvidenceCard.vue'
import InterpretationSource from '../components/Interpretation.vue?raw'
import Interpretation from '../components/Interpretation.vue'
import ScoutMapSource from '../components/ScoutMap.vue?raw'
import StepListSource from '../components/StepList.vue?raw'
import UsageLineSource from '../components/UsageLine.vue?raw'
import type { CellEvidence } from '../lib/api'
import { NO_DATA } from '../lib/format'
import ErrorsSource from '../lib/errors.ts?raw'
import PaletteSource from '../lib/palette.ts?raw'
import { useScoutStore } from '../stores/scout'
import { aCandidate, anExample } from './fixtures'

/** Every leaf path of an evidence object ("terrain.slope_p90_deg"); a null section counts as one path. */
function leafPaths(value: unknown, prefix = ''): string[] {
  if (value === null || typeof value !== 'object') return [prefix]
  return Object.entries(value).flatMap(([k, v]) => leafPaths(v, prefix ? `${prefix}.${k}` : k))
}

function shownFields(wrapper: ReturnType<typeof mount>): Set<string> {
  return new Set(wrapper.findAll('[data-field]').flatMap((el) => (el.attributes('data-field') ?? '').split(' ')))
}

const withSimilarity = (): CellEvidence => ({
  ...aCandidate().evidence,
  similarity: {
    reference: 'Comanche Solar',
    score: 0.83,
    fragment_id: '425U_916L_4',
    fragment_imagery_date: '2022-07-01',
    fragment_imagery_season: 'summer',
  },
})

let pinia: Pinia

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
})

describe('EvidenceCard', () => {
  it('renders every CellEvidence field', () => {
    const candidate = aCandidate({ evidence: withSimilarity() })
    const wrapper = mount(EvidenceCard, { props: { evidence: candidate.evidence, candidate } })

    const shown = shownFields(wrapper)
    const missing = leafPaths(candidate.evidence).filter((path) => !shown.has(path))
    expect(missing).toEqual([])
    const text = wrapper.text()
    expect(text).toContain('1.9°')
    expect(text).toContain('94%')
    expect(text).toContain('3.2 km')
    expect(text).toContain('VIIRS 2021')
    expect(text).toContain('2023-06-14, summer')
    expect(text).toContain('Comanche Solar')
    expect(text).toContain('0.83')
    expect(text).toContain(candidate.reasoning)
  })

  it('draws the score terms as bars, scaled 0-1', () => {
    const candidate = aCandidate()
    const wrapper = mount(EvidenceCard, { props: { evidence: candidate.evidence, candidate } })

    const rows = wrapper.findAll('.terms li')
    expect(rows.map((r) => r.attributes('data-term'))).toEqual(['flatness', 'low_vegetation', 'near_development'])
    const flat = rows[0]!
    expect(flat.get('.term-label').text()).toBe('Flatness')
    expect(flat.get('.term-value').text()).toBe('0.94')
    expect(flat.get('.fill').attributes('style')).toContain('width: 94%')
    expect(flat.get('[role="meter"]').attributes('aria-valuenow')).toBe('0.94')
    expect(wrapper.text()).toContain('0.87')
  })

  it('says "no data" for null vegetation, and notes snow risk', () => {
    const base = aCandidate().evidence
    const evidence: CellEvidence = {
      ...base,
      vegetation: { ...base.vegetation, ndvi_median: null, dense_veg_fraction: null, snow_risk: true },
    }
    const wrapper = mount(EvidenceCard, { props: { evidence, candidate: null } })

    expect(wrapper.get('[data-field="vegetation.ndvi_median"]').text()).toBe(NO_DATA)
    expect(wrapper.get('[data-field="vegetation.dense_veg_fraction"]').text()).toBe(NO_DATA)
    expect(wrapper.get('[data-field="vegetation.snow_risk"]').text()).toContain('Snow risk')
    expect(wrapper.text()).toContain('Not a candidate in this answer.')
    expect(wrapper.find('.terms').exists()).toBe(false)
  })

  it('names a described cell that has no score terms', () => {
    const candidate = aCandidate({ score: null, terms: {} })
    const wrapper = mount(EvidenceCard, { props: { evidence: candidate.evidence, candidate } })

    expect(wrapper.text()).toContain('not ranked')
    expect(wrapper.text()).toContain('No score terms: this cell was described, not ranked.')
  })

  it('emits close', async () => {
    const candidate = aCandidate()
    const wrapper = mount(EvidenceCard, { props: { evidence: candidate.evidence, candidate } })
    await wrapper.get('button.close').trigger('click')
    expect(wrapper.emitted('close')).toHaveLength(1)
  })
})

describe('CandidateList', () => {
  it('links hover and selection with the store both ways', async () => {
    const store = useScoutStore()
    store.showExample(anExample())
    const candidates = [aCandidate(), aCandidate({ rank: 2, cell_id: '452U_881L' })]
    const wrapper = mount(CandidateList, { props: { candidates }, global: { plugins: [pinia] } })
    const rows = wrapper.findAll('li')

    await rows[1]!.trigger('mouseenter')
    expect(store.hoveredCellId).toBe('452U_881L')
    expect(rows[1]!.classes()).toContain('hovered')
    await rows[1]!.trigger('mouseleave')
    expect(store.hoveredCellId).toBeNull()

    store.hoverCell('454U_863L') // as the map does on hover
    await wrapper.vm.$nextTick()
    expect(rows[0]!.classes()).toContain('hovered')
    expect(rows[1]!.classes()).not.toContain('hovered')

    await rows[0]!.get('button').trigger('click')
    expect(store.selectedCellId).toBe('454U_863L')
    expect(rows[0]!.classes()).toContain('selected')
    expect(rows[0]!.text()).toContain('Example County')
    expect(rows[0]!.text()).toContain('0.87')
  })
})

describe('Interpretation', () => {
  it('shows the area, the constraints and what was not evaluated', () => {
    const wrapper = mount(Interpretation, {
      props: {
        interpretation: {
          area: 'Weld County',
          constraints: ['slope p90 <= 5.0°'],
          not_evaluated: ['grid interconnection capacity: not in V1 data'],
        },
      },
    })
    expect(wrapper.text()).toContain('Weld County')
    expect(wrapper.text()).toContain('slope p90 <= 5.0°')
    expect(wrapper.text()).toContain('Not evaluated')
    expect(wrapper.text()).toContain('grid interconnection capacity: not in V1 data')
  })
})

describe('wording and color in the result components', () => {
  // What the page shows and paints: the sources without their comments, which state the rules themselves.
  const sources = Object.fromEntries(
    Object.entries({
      'Interpretation.vue': InterpretationSource,
      'CandidateList.vue': CandidateListSource,
      'EvidenceCard.vue': EvidenceCardSource,
      'ScoutMap.vue': ScoutMapSource,
      'StepList.vue': StepListSource,
      'UsageLine.vue': UsageLineSource,
      'ErrorNotice.vue': ErrorNoticeSource,
      'AccessKey.vue': AccessKeySource,
      'palette.ts': PaletteSource,
      'errors.ts': ErrorsSource,
    }).map(([name, source]) => [name, withoutComments(source)]),
  )

  it('uses none of the banned wording', () => {
    // Nighttime light is never grid capacity or electrical load (Boundaries); "load" alone is too common to ban.
    const banned =
      /\b(suitab\w*|buildable|permitted|connectable|engineering[- ]grade|good site|grid capacity|(?:electric(?:al)?|power) load|load (?:center|capacity))\b/gi
    for (const [name, source] of Object.entries(sources)) {
      expect([name, source.match(banned)]).toEqual([name, null])
    }
  })

  it('uses no red, amber or green', () => {
    const named = /\b(red|green|amber|orange|yellow|lime)\b/gi
    for (const [name, source] of Object.entries(sources)) {
      expect([name, source.match(named)]).toEqual([name, null])
      for (const hex of source.match(/#[0-9a-f]{6}\b/gi) ?? []) {
        expect([name, hex, isRedAmberOrGreen(hex)]).toEqual([name, hex, false])
      }
    }
  })
})

/** True for a saturated color whose hue is red, orange, amber, yellow or green (0-165°, or 330-360°). */
function isRedAmberOrGreen(hex: string): boolean {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255) as [number, number, number]
  const max = Math.max(r, g, b)
  const min = Math.min(r, g, b)
  const chroma = max - min
  if (chroma < 0.12) return false // grey
  let hue: number
  if (max === r) hue = 60 * (((g - b) / chroma) % 6)
  else if (max === g) hue = 60 * ((b - r) / chroma + 2)
  else hue = 60 * ((r - g) / chroma + 4)
  hue = (hue + 360) % 360
  return hue < 165 || hue >= 330
}

function withoutComments(source: string): string {
  return source
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/(^|[^:'"])\/\/.*$/gm, '$1')
}
