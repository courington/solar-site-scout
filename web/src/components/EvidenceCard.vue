<script setup lang="ts">
// A cell's evidence card: every CellEvidence field, the agent's reasoning and the score's terms as bars
// (SPEC.md, Frontend Behavior). Each value carries data-field with the evidence path(s) it shows, so the
// tests can check that none is left out. Nighttime light is described as lit area, never as grid or load.
import { computed } from 'vue'

import type { Candidate, CellEvidence, RankTerm } from '../lib/api'
import { deg, imagery, index, km, latLon, m, percent, radiance, score, termLabel } from '../lib/format'
import { ACCENT } from '../lib/palette'

const props = defineProps<{ evidence: CellEvidence; candidate: Candidate | null }>()
defineEmits<{ close: [] }>()

const terms = computed(() =>
  (Object.entries(props.candidate?.terms ?? {}) as [RankTerm, number][]).map(([term, value]) => ({
    term,
    label: termLabel(term),
    value,
    width: `${Math.round(Math.min(Math.max(value, 0), 1) * 100)}%`,
  })),
)
const t = computed(() => props.evidence.terrain)
const d = computed(() => props.evidence.development)
const v = computed(() => props.evidence.vegetation)
const s = computed(() => props.evidence.similarity)
</script>

<template>
  <article
    class="evidence-card"
    aria-labelledby="evidence-heading"
  >
    <header>
      <div>
        <h2 id="evidence-heading">
          <template v-if="candidate">
            Candidate {{ candidate.rank }}:
          </template>
          <span data-field="county">{{ evidence.county ?? 'County unknown' }}</span>
        </h2>
        <p class="where">
          <span
            class="cell-id"
            data-field="cell_id"
          >{{ evidence.cell_id }}</span>
          · <span data-field="lat lon">{{ latLon(evidence.lat, evidence.lon) }}</span>
        </p>
      </div>
      <button
        type="button"
        class="close"
        aria-label="Close the evidence card"
        @click="$emit('close')"
      >
        ×
      </button>
    </header>

    <section v-if="candidate">
      <h3>Score <span class="score">{{ score(candidate.score) }}</span></h3>
      <p class="note">
        A relative rank score, the weighted mean of these terms (each 0–1). It isn't a probability.
      </p>
      <ul
        v-if="terms.length > 0"
        class="terms"
      >
        <li
          v-for="term in terms"
          :key="term.term"
          :data-term="term.term"
        >
          <span class="term-label">{{ term.label }}</span>
          <span
            class="bar"
            role="meter"
            :aria-label="term.label"
            aria-valuemin="0"
            aria-valuemax="1"
            :aria-valuenow="term.value"
          ><span
            class="fill"
            :style="{ width: term.width, background: ACCENT }"
          /></span>
          <span class="term-value">{{ index(term.value) }}</span>
        </li>
      </ul>
      <p
        v-else
        class="note"
      >
        No score terms: this cell was described, not ranked.
      </p>
      <p class="reasoning">
        {{ candidate.reasoning }}
      </p>
    </section>
    <p
      v-else
      class="note"
    >
      Not a candidate in this answer.
    </p>

    <section>
      <h3>Terrain</h3>
      <dl>
        <dt>Slope, 90th percentile</dt>
        <dd data-field="terrain.slope_p90_deg">
          {{ deg(t.slope_p90_deg) }}
        </dd>
        <dt>Slope, mean</dt>
        <dd data-field="terrain.slope_mean_deg">
          {{ deg(t.slope_mean_deg) }}
        </dd>
        <dt>Flat share</dt>
        <dd data-field="terrain.flat_fraction">
          {{ percent(t.flat_fraction) }}
        </dd>
        <dt>South-facing share</dt>
        <dd data-field="terrain.south_fraction">
          {{ percent(t.south_fraction) }}
        </dd>
        <dt>Elevation, mean</dt>
        <dd data-field="terrain.elevation_mean_m">
          {{ m(t.elevation_mean_m) }}
        </dd>
      </dl>
    </section>

    <section>
      <h3>Development (from nighttime light)</h3>
      <dl>
        <dt>Distance to nearest lit area</dt>
        <dd data-field="development.dev_distance_km development.viirs_year">
          {{ km(d.dev_distance_km) }} <span class="aside">(VIIRS {{ d.viirs_year }})</span>
        </dd>
        <dt>Radiance, median</dt>
        <dd data-field="development.radiance_mean">
          {{ radiance(d.radiance_mean) }}
        </dd>
        <dt>Lit share</dt>
        <dd data-field="development.lit_fraction">
          {{ percent(d.lit_fraction) }}
        </dd>
      </dl>
    </section>

    <section>
      <h3>Vegetation (one Sentinel-2 image)</h3>
      <dl>
        <dt>Dense vegetation share</dt>
        <dd data-field="vegetation.dense_veg_fraction">
          {{ percent(v.dense_veg_fraction) }}
        </dd>
        <dt>NDVI, median</dt>
        <dd data-field="vegetation.ndvi_median">
          {{ index(v.ndvi_median) }}
        </dd>
        <dt>Clear-sky share</dt>
        <dd data-field="vegetation.clear_fraction">
          {{ percent(v.clear_fraction) }}
        </dd>
        <dt>Imagery</dt>
        <dd data-field="vegetation.imagery_date vegetation.imagery_season">
          {{ imagery(v.imagery_date, v.imagery_season) }}
        </dd>
      </dl>
      <p
        class="snow"
        data-field="vegetation.snow_risk"
      >
        <template v-if="v.snow_risk">
          Snow risk: winter imagery, or spring imagery at high elevation. Snow can hide vegetation, so the
          vegetation values may read low.
        </template>
        <template v-else>
          No snow risk flagged for this image.
        </template>
      </p>
    </section>

    <section
      v-if="s"
      data-field="similarity"
    >
      <h3>Similarity</h3>
      <dl>
        <dt>Reference</dt>
        <dd data-field="similarity.reference">
          {{ s.reference }}
        </dd>
        <dt>Similarity (cosine)</dt>
        <dd data-field="similarity.score">
          {{ index(s.score) }}
        </dd>
        <dt>Best fragment</dt>
        <dd
          class="cell-id"
          data-field="similarity.fragment_id"
        >
          {{ s.fragment_id }}
        </dd>
        <dt>Fragment imagery</dt>
        <dd data-field="similarity.fragment_imagery_date similarity.fragment_imagery_season">
          {{ imagery(s.fragment_imagery_date, s.fragment_imagery_season) }}
        </dd>
      </dl>
    </section>
  </article>
</template>

<style scoped>
.evidence-card {
  display: grid;
  gap: 0.75rem;
  padding: 0.75rem;
  border: 1px solid #9fb3c8;
  border-radius: 4px;
  background: #fff;
  font-size: 0.88rem;
}

header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.5rem;
}

h2 {
  margin: 0;
  font-size: 1rem;
}

h3 {
  margin: 0 0 0.3rem;
  font-size: 0.85rem;
}

.where {
  margin: 0.15rem 0 0;
  color: #52606d;
  font-size: 0.8rem;
}

.cell-id {
  font-family: ui-monospace, monospace;
}

.close {
  padding: 0 0.4rem;
  border: 0;
  background: transparent;
  color: #52606d;
  font-size: 1.3rem;
  line-height: 1;
  cursor: pointer;
}

.score {
  font-variant-numeric: tabular-nums;
}

.note,
.aside {
  color: #52606d;
  font-size: 0.8rem;
}

.note {
  margin: 0 0 0.3rem;
}

.terms {
  display: grid;
  gap: 0.25rem;
  margin: 0;
  padding: 0;
  list-style: none;
}

.terms li {
  display: grid;
  grid-template-columns: 7.5rem 1fr 2.5rem;
  align-items: center;
  gap: 0.5rem;
}

.bar {
  height: 0.5rem;
  overflow: hidden;
  border-radius: 2px;
  background: #e4e7eb;
}

.fill {
  display: block;
  height: 100%;
}

.term-value {
  font-variant-numeric: tabular-nums;
  text-align: right;
}

.reasoning {
  margin: 0.5rem 0 0;
}

dl {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 0.2rem 0.75rem;
  margin: 0;
}

dt {
  color: #52606d;
}

dd {
  margin: 0;
  font-variant-numeric: tabular-nums;
}

.snow {
  margin: 0.4rem 0 0;
  color: #3e4c59;
  font-size: 0.8rem;
}
</style>
