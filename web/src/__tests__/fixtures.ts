// Synthetic responses in the shape of SPEC.md's API Contract. The values are made up, not from the store
// (Open Question 3 keeps dataset-derived values out of git).

import type { Candidate, Example, ScoutResponse } from '../lib/api'

export function aCandidate(overrides: Partial<Candidate> = {}): Candidate {
  const cellId = overrides.cell_id ?? '454U_863L'
  return {
    rank: 1,
    cell_id: cellId,
    score: 0.87,
    terms: { flatness: 0.94, low_vegetation: 0.96, near_development: 0.68 },
    reasoning: 'Slope p90 of 1.9° with 94% of the cell at or under 5°; 3.2 km from the nearest lit area.',
    evidence: {
      cell_id: cellId,
      lat: 38.9,
      lon: -103.4,
      county: 'Example County',
      terrain: {
        slope_mean_deg: 1.1,
        slope_p90_deg: 1.9,
        flat_fraction: 0.94,
        south_fraction: 0.21,
        elevation_mean_m: 1650,
      },
      development: { dev_distance_km: 3.2, radiance_mean: 0.6, lit_fraction: 0.02, viirs_year: 2021 },
      vegetation: {
        ndvi_median: 0.21,
        dense_veg_fraction: 0.04,
        clear_fraction: 0.98,
        imagery_date: '2023-06-14',
        imagery_season: 'summer',
        snow_risk: false,
      },
      similarity: null,
    },
    ...overrides,
  }
}

export function aResponse(candidate: Partial<Candidate> = {}, cached = false): ScoutResponse {
  return {
    answer: {
      interpretation: {
        area: 'eastern Colorado preset',
        constraints: ['slope p90 <= 5.0°', 'distance to lit area <= 10 km'],
        not_evaluated: [],
      },
      candidates: [aCandidate(candidate)],
      summary: 'One candidate.',
      caveats: ['Screening only: not an engineering, permitting or interconnection assessment.'],
    },
    steps: [
      { tool: 'resolve_area', input: { kind: 'region', name: 'eastern Colorado' }, result_count: 812, ms: 4, error: null },
    ],
    usage: {
      model: 'anthropic:claude-haiku-5-5',
      requests: 6,
      input_tokens: 9800,
      output_tokens: 900,
      cost_usd: 0.006,
      latency_ms: 6400,
    },
    data: {
      dem: 'Core-DEM@abc123',
      viirs_years: '2016–2023',
      s2l2a: 'Core-S2L2A@def456',
      siglip: 'Core-S2RGB-SigLIP@789abc',
    },
    cached,
    trace_id: cached ? null : '0123456789abcdef0123456789abcdef',
  }
}

export function anExample(): Example {
  return {
    question: 'Find flat, unforested land within 10 km of existing development in eastern Colorado.',
    response: aResponse({}, true),
  }
}
