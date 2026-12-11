<script setup lang="ts">
// The one page: the question and results in a left panel, the map filling the rest (SPEC.md, Frontend Behavior).
// Task 24 replaces the plain results list with the interpretation, the candidate list and the evidence card.

import { onMounted } from 'vue'

import Attribution from '../components/Attribution.vue'
import QuestionBox from '../components/QuestionBox.vue'
import ScoutMap from '../components/ScoutMap.vue'
import { score } from '../lib/format'
import { useScoutStore } from '../stores/scout'

const store = useScoutStore()

onMounted(() => {
  void store.loadExamples()
})
</script>

<template>
  <div class="home">
    <aside class="panel">
      <header>
        <h1>sitescout</h1>
        <p class="tagline">
          First-pass desk screening for utility-scale solar in Colorado, one ~10 km cell at a time.
        </p>
      </header>

      <QuestionBox />

      <p
        v-if="store.status === 'error' && store.error"
        class="error"
        role="alert"
      >
        {{ store.error.message }}
      </p>

      <section
        v-if="store.response"
        class="results"
        aria-label="Answer"
      >
        <p
          v-if="store.isCached"
          class="cached"
        >
          Example answer (cached)
        </p>
        <p class="summary">
          {{ store.response.answer.summary }}
        </p>
        <ol
          v-if="store.candidates.length > 0"
          class="candidates"
          aria-label="Candidate cells"
        >
          <li
            v-for="candidate in store.candidates"
            :key="candidate.cell_id"
          >
            <span class="rank">{{ candidate.rank }}</span>
            <span>{{ candidate.evidence.county ?? 'County unknown' }}</span>
            <span class="cell-id">{{ candidate.cell_id }}</span>
            <span class="score">{{ score(candidate.score) }}</span>
          </li>
        </ol>
        <p v-else>
          No candidate cells met every constraint.
        </p>
      </section>

      <Attribution />
    </aside>

    <ScoutMap class="map" />
  </div>
</template>

<style scoped>
.home {
  display: grid;
  grid-template-columns: minmax(320px, 420px) 1fr;
  height: 100vh;
}

.panel {
  display: flex;
  flex-direction: column;
  gap: 1rem;
  padding: 1rem 1.25rem;
  overflow-y: auto;
  border-right: 1px solid #d5dbe3;
  background: #f8f9fb;
}

h1 {
  margin: 0;
  font-size: 1.3rem;
}

.tagline {
  margin: 0.2rem 0 0;
  color: #52606d;
  font-size: 0.9rem;
}

.error {
  margin: 0;
  padding: 0.6rem 0.75rem;
  border-left: 3px solid #1f2933;
  background: #eef1f5;
}

.results {
  display: grid;
  gap: 0.5rem;
}

.cached {
  justify-self: start;
  margin: 0;
  padding: 0.1rem 0.5rem;
  border-radius: 999px;
  background: #e1e8f0;
  color: #1f4e79;
  font-size: 0.8rem;
  font-weight: 600;
}

.summary {
  margin: 0;
}

.candidates {
  display: grid;
  gap: 0.25rem;
  margin: 0;
  padding: 0;
  list-style: none;
}

.candidates li {
  display: grid;
  grid-template-columns: 1.5rem 1fr auto auto;
  gap: 0.5rem;
  padding: 0.3rem 0;
  border-bottom: 1px solid #e4e7eb;
  font-size: 0.9rem;
}

.rank {
  font-weight: 600;
}

.cell-id {
  color: #7b8794;
  font-family: ui-monospace, monospace;
  font-size: 0.8rem;
}

.score {
  font-variant-numeric: tabular-nums;
}

.map {
  height: 100vh;
}

.panel > :last-child {
  margin-top: auto;
}

@media (width <= 760px) {
  .home {
    grid-template-columns: 1fr;
    grid-template-rows: auto 60vh;
    height: auto;
  }

  .map {
    height: 60vh;
    order: -1;
  }

  .panel {
    border-right: 0;
  }
}
</style>
