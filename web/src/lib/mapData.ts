// GeoJSON for the map's candidate layers, built from the answer and the cell grid. Pure, so it's testable
// without a map.
import type { Candidate, CellFeatureCollection, GeoJSONPolygon } from './api'
import { rankColor, rankTextColor } from './palette'

export interface CandidateFeature {
  type: 'Feature'
  geometry: GeoJSONPolygon
  properties: { cell_id: string; rank: number; color: string }
}

export interface LabelFeature {
  type: 'Feature'
  geometry: { type: 'Point'; coordinates: [number, number] }
  properties: { cell_id: string; rank: number; label: string; text: string }
}

export interface Collection<F> {
  type: 'FeatureCollection'
  features: F[]
}

/** Each candidate's footprint from the grid, filled by rank. A candidate missing from the grid is left out. */
export function candidateAreas(grid: CellFeatureCollection | null, candidates: Candidate[]): Collection<CandidateFeature> {
  const footprints = new Map((grid?.features ?? []).map((f) => [f.properties.cell_id, f.geometry]))
  const features: CandidateFeature[] = []
  for (const c of candidates) {
    const geometry = footprints.get(c.cell_id)
    if (geometry) features.push({ type: 'Feature', geometry, properties: { cell_id: c.cell_id, rank: c.rank, color: rankColor(c.rank) } })
  }
  return { type: 'FeatureCollection', features }
}

/** A rank number at each candidate's center. */
export function candidateLabels(candidates: Candidate[]): Collection<LabelFeature> {
  return {
    type: 'FeatureCollection',
    features: candidates.map((c) => ({
      type: 'Feature',
      geometry: { type: 'Point', coordinates: [c.evidence.lon, c.evidence.lat] },
      properties: { cell_id: c.cell_id, rank: c.rank, label: String(c.rank), text: rankTextColor(c.rank) },
    })),
  }
}

/** The [[west, south], [east, north]] box around some features, or null for none. */
export function bounds(areas: Collection<CandidateFeature>): [[number, number], [number, number]] | null {
  let west = Infinity
  let south = Infinity
  let east = -Infinity
  let north = -Infinity
  for (const f of areas.features) {
    for (const ring of f.geometry.coordinates) {
      for (const [lon, lat] of ring) {
        west = Math.min(west, lon)
        east = Math.max(east, lon)
        south = Math.min(south, lat)
        north = Math.max(north, lat)
      }
    }
  }
  return Number.isFinite(west) ? [[west, south], [east, north]] : null
}
