import { describe, expect, it } from 'vitest'

import type { Usage } from '../lib/api'
import {
  NO_DATA,
  cost,
  deg,
  elapsed,
  imagery,
  index,
  km,
  latLon,
  m,
  modelName,
  percent,
  radiance,
  score,
  seconds,
  termLabel,
  usageLine,
} from '../lib/format'

describe('km', () => {
  it('keeps one decimal under 10 km and whole kilometres above', () => {
    expect(km(3.24)).toBe('3.2 km')
    expect(km(0.5)).toBe('0.5 km')
    expect(km(0)).toBe('0 km')
    expect(km(9.94)).toBe('9.9 km')
    expect(km(15.4)).toBe('15 km')
    expect(km(102.6)).toBe('103 km')
  })

  it('says "no data" for a missing value', () => {
    expect(km(null)).toBe(NO_DATA)
    expect(km(undefined)).toBe(NO_DATA)
    expect(km(Number.NaN)).toBe(NO_DATA)
  })
})

describe('m', () => {
  it('rounds to whole metres with a thousands separator', () => {
    expect(m(1650)).toBe('1,650 m')
    expect(m(3702.4)).toBe('3,702 m')
    expect(m(999.5)).toBe('1,000 m')
    expect(m(null)).toBe(NO_DATA)
  })
})

describe('deg', () => {
  it('keeps one decimal', () => {
    expect(deg(1.94)).toBe('1.9°')
    expect(deg(5)).toBe('5°')
    expect(deg(44.46)).toBe('44.5°')
    expect(deg(-0.01)).toBe('0°')
    expect(deg(null)).toBe(NO_DATA)
  })
})

describe('percent', () => {
  it('shows a 0-1 fraction as a whole percentage', () => {
    expect(percent(0.94)).toBe('94%')
    expect(percent(0.2)).toBe('20%')
    expect(percent(0)).toBe('0%')
    expect(percent(1)).toBe('100%')
  })

  it('never rounds a small share to 0% or a near-total one to 100%', () => {
    expect(percent(0.0003)).toBe('<1%')
    expect(percent(0.004)).toBe('<1%')
    expect(percent(0.005)).toBe('1%')
    expect(percent(0.996)).toBe('>99%')
  })

  it('says "no data" for null vegetation', () => {
    expect(percent(null)).toBe(NO_DATA)
  })
})

describe('cost', () => {
  it('keeps two significant figures under a dollar', () => {
    expect(cost(0.0025)).toBe('$0.0025')
    expect(cost(0.006)).toBe('$0.006')
    expect(cost(0.00913)).toBe('$0.0091')
    expect(cost(0.03)).toBe('$0.03')
    expect(cost(0.123)).toBe('$0.12')
    expect(cost(0.5)).toBe('$0.50')
  })

  it('shows cents from a dollar up', () => {
    expect(cost(3)).toBe('$3.00')
    expect(cost(1.239)).toBe('$1.24')
  })

  it('handles zero and an unknown cost', () => {
    expect(cost(0)).toBe('$0')
    expect(cost(null)).toBe('cost unknown')
  })
})

describe('seconds', () => {
  it('shows one decimal under a minute', () => {
    expect(seconds(6400)).toBe('6.4 s')
    expect(seconds(15_900)).toBe('15.9 s')
    expect(seconds(300)).toBe('0.3 s')
    expect(seconds(4)).toBe('0.0 s')
  })

  it('switches to minutes at a minute', () => {
    expect(seconds(59_960)).toBe('1 min')
    expect(seconds(65_000)).toBe('1 min 5 s')
    expect(seconds(90_000)).toBe('1 min 30 s')
  })

  it('says "no data" for a missing duration', () => {
    expect(seconds(null)).toBe(NO_DATA)
  })
})

describe('elapsed', () => {
  it('counts whole seconds for the spinner', () => {
    expect(elapsed(0)).toBe('0 s')
    expect(elapsed(12_999)).toBe('12 s')
    expect(elapsed(-5)).toBe('0 s')
  })
})

describe('score', () => {
  it('keeps two decimals, and names an unranked cell', () => {
    expect(score(0.87)).toBe('0.87')
    expect(score(0.5)).toBe('0.50')
    expect(score(null)).toBe('not ranked')
  })
})

describe('modelName', () => {
  it('reads an Anthropic model id the way people say it', () => {
    expect(modelName('anthropic:claude-haiku-5-5')).toBe('Haiku 5.5')
    expect(modelName('anthropic:claude-opus-5-5')).toBe('Opus 5.5')
    expect(modelName('claude-sonnet-5')).toBe('Sonnet 5')
    expect(modelName('anthropic:claude-haiku-4-5-20251001')).toBe('Haiku 4.5')
  })

  it('leaves other ids alone, minus the provider', () => {
    expect(modelName('openai:gpt-5.2')).toBe('gpt-5.2')
    expect(modelName('test')).toBe('test')
  })
})

describe('usageLine', () => {
  it('joins cost, time and model', () => {
    const usage: Usage = {
      model: 'anthropic:claude-haiku-5-5',
      requests: 6,
      input_tokens: 9800,
      output_tokens: 900,
      cost_usd: 0.006,
      latency_ms: 6400,
    }
    expect(usageLine(usage)).toBe('$0.006 · 6.4 s · Haiku 5.5')
    expect(usageLine({ ...usage, cost_usd: null })).toBe('cost unknown · 6.4 s · Haiku 5.5')
  })
})

describe('evidence values', () => {
  it('formats radiance with its unit', () => {
    expect(radiance(0.6)).toBe('0.6 nW/cm²/sr')
    expect(radiance(12.345)).toBe('12.35 nW/cm²/sr')
    expect(radiance(null)).toBe(NO_DATA)
  })

  it('keeps two decimals for NDVI and similarity, with a true minus sign', () => {
    expect(index(0.21)).toBe('0.21')
    expect(index(-0.02)).toBe('−0.02')
    expect(index(0.5)).toBe('0.50')
    expect(index(null)).toBe(NO_DATA)
  })

  it('gives a center with hemispheres', () => {
    expect(latLon(38.9, -103.4)).toBe('38.90° N, 103.40° W')
  })

  it('joins an imagery date and season', () => {
    expect(imagery('2023-06-14', 'summer')).toBe('2023-06-14, summer')
  })

  it('names each rank term, without calling nighttime light anything else', () => {
    expect(termLabel('near_development')).toBe('Near a lit area')
    expect(termLabel('low_vegetation')).toBe('Low vegetation')
  })
})
