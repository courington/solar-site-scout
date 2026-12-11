<script setup lang="ts">
// The full-height map of Colorado: Mapbox Outdoors with a satellite toggle, the cell grid drawn faintly, and
// the candidates filled in one sequential hue with their rank numbers. Hover and selection are shared with the
// candidate list through the store, so each highlights the other. Clicking any cell opens its evidence card.
// Without a Mapbox token it shows a note instead, and the rest of the page works as before (SPEC.md, Testing
// Strategy: the e2e run has no token). mapbox-gl is loaded only when there is a token to use it with.

import type { GeoJSONSource, Map as MapboxMap, MapMouseEvent } from 'mapbox-gl'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { bounds, candidateAreas, candidateLabels } from '../lib/mapData'
import { ACCENT, HOVER_OUTLINE } from '../lib/palette'
import { useScoutStore } from '../stores/scout'

type Basemap = 'outdoors' | 'satellite'

const STYLES: Record<Basemap, string> = {
  outdoors: 'mapbox://styles/mapbox/outdoors-v12',
  satellite: 'mapbox://styles/mapbox/satellite-streets-v12',
}
const COLORADO: [[number, number], [number, number]] = [
  [-109.06, 36.99],
  [-102.04, 41.0],
]
const GRID = 'cells'
const AREAS = 'candidates'
const LABELS = 'candidate-labels'
const LAYER = {
  gridHit: 'cells-hit', // transparent fill: makes every cell clickable
  grid: 'cells-grid',
  fill: 'candidates-fill',
  hover: 'candidates-hover',
  selected: 'cells-selected',
  labels: 'candidate-labels',
} as const
const NONE = '__none__' // a cell id no feature has, for filters with nothing to match

const store = useScoutStore()
const container = ref<HTMLDivElement | null>(null)
const basemap = ref<Basemap>('outdoors')
const token = (import.meta.env.VITE_MAPBOX_TOKEN ?? '').trim()
const note = ref<string | null>(
  token ? null : 'Map unavailable: no Mapbox token is set. Questions and answers still work.',
)

const areas = computed(() => candidateAreas(store.cellGrid, store.candidates))
const labels = computed(() => candidateLabels(store.candidates))

let map: MapboxMap | null = null
// True between a style's load and the next style switch. map.isStyleLoaded() is false while tiles or
// sprites are still loading, which would skip the layers when the grid arrives after the style.
let styleReady = false

function idFilter(cellId: string | null): ['==', ['get', string], string] {
  return ['==', ['get', 'cell_id'], cellId ?? NONE]
}

/** Add the sources and layers to the current style. A style switch drops them, so this runs on every load. */
function addLayers(): void {
  if (!map || !store.cellGrid || !styleReady || map.getSource(GRID)) return
  const satellite = basemap.value === 'satellite'
  map.addSource(GRID, { type: 'geojson', data: store.cellGrid })
  map.addSource(AREAS, { type: 'geojson', data: areas.value })
  map.addSource(LABELS, { type: 'geojson', data: labels.value })
  map.addLayer({ id: LAYER.gridHit, type: 'fill', source: GRID, paint: { 'fill-opacity': 0 } })
  map.addLayer({
    id: LAYER.grid,
    type: 'line',
    source: GRID,
    paint: {
      'line-color': satellite ? '#ffffff' : '#4a5361',
      'line-opacity': satellite ? 0.3 : 0.22,
      'line-width': 0.6,
    },
  })
  map.addLayer({
    id: LAYER.fill,
    type: 'fill',
    source: AREAS,
    paint: { 'fill-color': ['get', 'color'], 'fill-opacity': 0.72, 'fill-outline-color': '#ffffff' },
  })
  map.addLayer({
    id: LAYER.hover,
    type: 'line',
    source: AREAS,
    filter: idFilter(store.hoveredCellId),
    paint: { 'line-color': satellite ? '#ffffff' : HOVER_OUTLINE, 'line-width': 2.5 },
  })
  map.addLayer({
    id: LAYER.selected,
    type: 'line',
    source: GRID,
    filter: idFilter(store.selectedCellId),
    paint: { 'line-color': satellite ? '#ffffff' : ACCENT, 'line-width': 3.5 },
  })
  map.addLayer({
    id: LAYER.labels,
    type: 'symbol',
    source: LABELS,
    layout: {
      'text-field': ['get', 'label'],
      'text-size': 13,
      'text-font': ['DIN Pro Bold', 'Arial Unicode MS Bold'],
      'text-allow-overlap': true,
    },
    paint: { 'text-color': ['get', 'text'] },
  })
}

function setCandidates(): void {
  if (!map || !styleReady) return
  map.getSource<GeoJSONSource>(AREAS)?.setData(areas.value)
  map.getSource<GeoJSONSource>(LABELS)?.setData(labels.value)
  const box = bounds(areas.value)
  if (box) map.fitBounds(box, { padding: 60, maxZoom: 9, duration: 600 })
}

function cellAt(event: MapMouseEvent, layer: string): string | null {
  const id: unknown = map?.queryRenderedFeatures(event.point, { layers: [layer] })[0]?.properties?.cell_id
  return typeof id === 'string' ? id : null
}

onMounted(async () => {
  if (!token || !container.value) return
  try {
    const [{ default: mapboxgl }] = await Promise.all([
      import('mapbox-gl'),
      import('mapbox-gl/dist/mapbox-gl.css'),
    ])
    if (!container.value) return
    map = new mapboxgl.Map({
      container: container.value,
      accessToken: token,
      style: STYLES[basemap.value],
      bounds: COLORADO,
      fitBoundsOptions: { padding: 24 },
    })
    map.addControl(new mapboxgl.NavigationControl({ showCompass: false }), 'top-right')
    map.addControl(new mapboxgl.ScaleControl({ unit: 'metric' }), 'bottom-right')
    map.on('style.load', () => {
      styleReady = true
      addLayers()
    })
    map.on('error', (event) => {
      // A rejected token (wrong domain, revoked) arrives here; the page keeps working without the map.
      const status = (event.error as { status?: number } | undefined)?.status
      if (status === 401 || status === 403) note.value = 'Map unavailable: the Mapbox token was refused.'
    })
    map.on('mousemove', LAYER.fill, (event) => {
      const id = cellAt(event, LAYER.fill)
      if (id !== store.hoveredCellId) store.hoverCell(id)
    })
    map.on('mouseleave', LAYER.fill, () => store.hoverCell(null))
    map.on('mouseenter', LAYER.gridHit, () => {
      if (map) map.getCanvas().style.cursor = 'pointer'
    })
    map.on('mouseleave', LAYER.gridHit, () => {
      if (map) map.getCanvas().style.cursor = ''
    })
    map.on('click', LAYER.gridHit, (event) => {
      const id = cellAt(event, LAYER.gridHit)
      if (id) void store.selectCell(id)
    })
  } catch {
    note.value = 'Map unavailable: the map could not start in this browser.'
    return
  }
  await store.loadCellGrid()
  addLayers()
  setCandidates()
})

watch(basemap, (next) => {
  if (!map) return
  styleReady = false
  map.setStyle(STYLES[next])
})

watch(areas, setCandidates)

watch(
  () => store.hoveredCellId,
  (id) => {
    if (map?.getLayer(LAYER.hover)) map.setFilter(LAYER.hover, idFilter(id))
  },
)

watch(
  () => store.selectedCellId,
  (id) => {
    if (map?.getLayer(LAYER.selected)) map.setFilter(LAYER.selected, idFilter(id))
  },
)

onBeforeUnmount(() => {
  map?.remove()
  map = null
})
</script>

<template>
  <div class="scout-map">
    <div
      v-if="!note"
      ref="container"
      class="canvas"
      role="region"
      aria-label="Map of Colorado with the candidate cells"
    />
    <p
      v-else
      class="unavailable"
      role="note"
    >
      {{ note }}
    </p>
    <div
      v-if="!note"
      class="basemap"
      role="group"
      aria-label="Basemap"
    >
      <button
        type="button"
        :aria-pressed="basemap === 'outdoors'"
        @click="basemap = 'outdoors'"
      >
        Outdoors
      </button>
      <button
        type="button"
        :aria-pressed="basemap === 'satellite'"
        @click="basemap = 'satellite'"
      >
        Satellite
      </button>
    </div>
    <p
      v-if="!note && store.cellGridError"
      class="grid-error"
      role="status"
    >
      The cell grid didn't load: {{ store.cellGridError.message }}
    </p>
  </div>
</template>

<style scoped>
.scout-map {
  position: relative;
  height: 100%;
  min-height: 320px;
  background: #e8ebef;
}

.canvas {
  position: absolute;
  inset: 0;
}

.unavailable {
  display: grid;
  place-items: center;
  height: 100%;
  margin: 0;
  padding: 2rem;
  color: #4a5361;
  text-align: center;
}

.basemap {
  position: absolute;
  top: 10px;
  left: 10px;
  display: flex;
  overflow: hidden;
  border-radius: 4px;
  box-shadow: 0 0 0 2px rgb(0 0 0 / 10%);
}

.basemap button {
  padding: 0.3rem 0.7rem;
  border: 0;
  background: #fff;
  color: #1f2933;
  font: inherit;
  font-size: 0.85rem;
  cursor: pointer;
}

.basemap button[aria-pressed='true'] {
  background: #1f2933;
  color: #fff;
}

.grid-error {
  position: absolute;
  bottom: 2.5rem;
  left: 10px;
  margin: 0;
  padding: 0.3rem 0.6rem;
  border-radius: 4px;
  background: rgb(255 255 255 / 90%);
  font-size: 0.85rem;
}
</style>
