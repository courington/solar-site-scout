import { describe, expect, it } from 'vitest'

import { ApiError, type ErrorCode, type ErrorResponse } from '../lib/api'
import { errorNotice } from '../lib/errors'
import { stepInput, stepResult, stepTime, wait } from '../lib/format'
import { traceUrl } from '../lib/trace'

const TRACE = '0123456789abcdef0123456789abcdef'

function refused(status: number, code: ErrorCode, message: string, retryAfterS: number | null = null): ApiError {
  const body: ErrorResponse = { error: code, reason: null, message, steps: [], usage: null }
  return new ApiError(status, message, body, retryAfterS)
}

describe('wait', () => {
  it('rounds up, so it never says too soon', () => {
    expect(wait(0)).toBe('1 s')
    expect(wait(45)).toBe('45 s')
    expect(wait(61)).toBe('2 min')
    expect(wait(720)).toBe('12 min')
    expect(wait(3553)).toBe('1 h')
    expect(wait(11_100)).toBe('3 h 5 min')
  })
})

describe('steps', () => {
  it('puts a call\'s inputs on one line, nested weights included', () => {
    expect(stepInput({ cell_set_id: 's1', max_slope_p90_deg: 5.0, min_flat_fraction: 0.6 })).toBe(
      'cell_set_id s1 · max_slope_p90_deg 5 · min_flat_fraction 0.6',
    )
    expect(stepInput({ cell_set_id: 's4', weights: { flatness: 0.4, near_development: 0.3 }, limit: 10 })).toBe(
      'cell_set_id s4 · weights flatness 0.4, near_development 0.3 · limit 10',
    )
    expect(stepInput({ cell_ids: ['990D_37L', '991D_37L'], reference: null })).toBe('cell_ids 990D_37L, 991D_37L')
    expect(stepInput({})).toBe('no inputs')
  })

  it('times a call in milliseconds under a second', () => {
    expect(stepTime(27)).toBe('27 ms')
    expect(stepTime(0)).toBe('0 ms')
    expect(stepTime(999.6)).toBe('1.0 s')
    expect(stepTime(1840)).toBe('1.8 s')
  })

  it('counts the cells a call kept', () => {
    const step = { tool: 'filter_terrain', input: {}, ms: 17, error: null }
    expect(stepResult({ ...step, result_count: 817 })).toBe('817 cells')
    expect(stepResult({ ...step, result_count: 1 })).toBe('1 cell')
    expect(stepResult({ ...step, result_count: 1200 })).toBe('1,200 cells')
    expect(stepResult({ ...step, result_count: null })).toBe('')
  })
})

describe('errorNotice', () => {
  it('says when to ask again after the hourly limit, and points to the key and the examples', () => {
    const notice = errorNotice(refused(429, 'rate_limited', "That's 5 live questions this hour.", 720), false)
    expect(notice.title).toBe('Hourly limit reached')
    expect(notice.message).toBe("That's 5 live questions this hour.")
    expect(notice.next).toBe(
      'You can ask again in 12 min. An access key raises the limit. The example answers still open, at no cost.',
    )
  })

  it('doesn\'t offer a key to someone already using one', () => {
    const notice = errorNotice(refused(429, 'rate_limited', "That's 50 live questions this hour.", 60), true)
    expect(notice.next).not.toContain('access key')
  })

  it('copes with a 429 without Retry-After', () => {
    expect(errorNotice(refused(429, 'rate_limited', 'Limited.'), false).next).toContain('within the hour')
  })

  it('says live questions resume at midnight UTC after the daily cap', () => {
    const notice = errorNotice(refused(503, 'daily_cap_reached', 'Spent.', 4000), false)
    expect(notice.next).toBe(
      'Live questions resume in 1 h 7 min, at midnight UTC. The example answers still open, at no cost.',
    )
  })

  it('asks to check or clear a refused key', () => {
    const notice = errorNotice(refused(401, 'invalid_access_key', 'That access key is unknown or has expired.'), true)
    expect(notice.next).toBe('Check the key, or clear it to ask without one.')
  })

  it('handles a server that can\'t be reached and a rejected question', () => {
    expect(errorNotice(new ApiError(0, 'The sitescout server could not be reached.'), false).title).toBe(
      'No connection',
    )
    expect(errorNotice(new ApiError(422, 'Too short.'), false)).toEqual({
      title: 'Question not accepted',
      message: 'Too short.',
      next: null,
    })
  })
})

describe('traceUrl', () => {
  const PROJECT = 'https://logfire-us.pydantic.dev/someone/sitescout'

  it('links to the trace in the project', () => {
    expect(traceUrl(PROJECT, TRACE)).toBe(`${PROJECT}?q=trace_id%3D%27${TRACE}%27`)
    expect(traceUrl(`${PROJECT}/`, TRACE)).toBe(`${PROJECT}?q=trace_id%3D%27${TRACE}%27`)
  })

  it('gives no link without a project, a trace or a well-formed id', () => {
    expect(traceUrl(undefined, TRACE)).toBeNull()
    expect(traceUrl('  ', TRACE)).toBeNull()
    expect(traceUrl(PROJECT, null)).toBeNull()
    expect(traceUrl(PROJECT, "x' or 1=1")).toBeNull()
    expect(traceUrl('javascript:alert(1)', TRACE)).toBeNull()
    expect(traceUrl('http://logfire.example/p', TRACE)).toBeNull()
  })
})
