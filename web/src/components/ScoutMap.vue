<script setup lang="ts">
// The full-height map of Colorado: Mapbox Outdoors with a satellite toggle, and the cell grid drawn faintly.
// Without a Mapbox token it shows a note instead, and the rest of the page works as before (SPEC.md, Testing
// Strategy: the e2e run has no token). mapbox-gl is loaded only when there is a token to use it with.

import type { GeoJSONSource, Map as MapboxMap } from 'mapbox-gl'
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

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
const GRID_SOURCE = 'cells'
const GRID_LAYER = 'cells-grid'

const store = useScoutStore()
const container = ref<HTMLDivElement | null>(null)
const basemap = ref<Basemap>('outdoors')
const token = (import.meta.env.VITE_MAPBOX_TOKEN ?? '').trim()
const note = ref<string | null>(
  token ? null : 'Map unavailable: no Mapbox token is set. Questions and answers still work.',
)

let map: MapboxMap | null = null
// True between a style's load and the next style switch. map.isStyleLoaded() is false while tiles or
// sprites are still loading, which would skip the grid when it arrives after the style.
let styleReady = false

/** Add the grid to the current style. A style switch drops custom sources, so this runs on every style load. */
function addGrid(): void {
  if (!map || !store.cellGrid || !styleReady) return
  const source = map.getSource<GeoJSONSource>(GRID_SOURCE)
  if (source) {
    source.setData(store.cellGrid)
    return
  }
  map.addSource(GRID_SOURCE, { type: 'geojson', data: store.cellGrid })
  map.addLayer({
    id: GRID_LAYER,
    type: 'line',
    source: GRID_SOURCE,
    paint: {
      'line-color': basemap.value === 'satellite' ? '#ffffff' : '#4a5361',
      'line-opacity': basemap.value === 'satellite' ? 0.3 : 0.22,
      'line-width': 0.6,
    },
  })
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
      addGrid()
    })
    map.on('error', (event) => {
      // A rejected token (wrong domain, revoked) arrives here; the page keeps working without the map.
      const status = (event.error as { status?: number } | undefined)?.status
      if (status === 401 || status === 403) note.value = 'Map unavailable: the Mapbox token was refused.'
    })
  } catch {
    note.value = 'Map unavailable: the map could not start in this browser.'
    return
  }
  await store.loadCellGrid()
  addGrid()
})

watch(basemap, (next) => {
  if (!map) return
  styleReady = false
  map.setStyle(STYLES[next])
})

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
