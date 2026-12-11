import { describe, expect, it } from 'vitest'

import type { CellFeatureCollection } from '../lib/api'
import { bounds, candidateAreas, candidateLabels } from '../lib/mapData'
import { RANK_COLORS } from '../lib/palette'
import { aCandidate } from './fixtures'

function square(cellId: string, west: number, south: number): CellFeatureCollection['features'][number] {
  const ring: [number, number][] = [
    [west, south],
    [west + 0.1, south],
    [west + 0.1, south + 0.1],
    [west, south + 0.1],
    [west, south],
  ]
  return { type: 'Feature', geometry: { type: 'Polygon', coordinates: [ring] }, properties: { cell_id: cellId } }
}

const GRID: CellFeatureCollection = {
  type: 'FeatureCollection',
  features: [square('454U_863L', -103.5, 38.8), square('452U_881L', -104.2, 40.1), square('400U_900L', -105, 37)],
}

describe('candidate map layers', () => {
  it('fills each candidate footprint in its rank color, darkest first', () => {
    const areas = candidateAreas(GRID, [
      aCandidate(),
      aCandidate({ rank: 2, cell_id: '452U_881L' }),
      aCandidate({ rank: 3, cell_id: '999U_999L' }), // not in the grid
    ])
    expect(areas.features.map((f) => f.properties)).toEqual([
      { cell_id: '454U_863L', rank: 1, color: RANK_COLORS[0] },
      { cell_id: '452U_881L', rank: 2, color: RANK_COLORS[1] },
    ])
    expect(candidateAreas(null, [aCandidate()]).features).toEqual([])
  })

  it('labels each candidate with its rank at its center', () => {
    const [label] = candidateLabels([aCandidate()]).features
    expect(label?.geometry.coordinates).toEqual([-103.4, 38.9])
    expect(label?.properties).toMatchObject({ cell_id: '454U_863L', label: '1', text: '#ffffff' })
  })

  it('bounds the candidates, or gives null for none', () => {
    const areas = candidateAreas(GRID, [aCandidate(), aCandidate({ rank: 2, cell_id: '452U_881L' })])
    const box = bounds(areas)
    expect(box?.[0][0]).toBeCloseTo(-104.2)
    expect(box?.[0][1]).toBeCloseTo(38.8)
    expect(box?.[1][0]).toBeCloseTo(-103.4)
    expect(box?.[1][1]).toBeCloseTo(40.2)
    expect(bounds(candidateAreas(GRID, []))).toBeNull()
  })
})
