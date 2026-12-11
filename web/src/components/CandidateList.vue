<script setup lang="ts">
// The ranked candidates: rank, county and score. Hovering a row highlights its cell on the map, hovering a
// cell highlights its row, and clicking either opens the evidence card.
import type { Candidate } from '../lib/api'
import { score } from '../lib/format'
import { rankColor, rankTextColor } from '../lib/palette'
import { useScoutStore } from '../stores/scout'

defineProps<{ candidates: Candidate[] }>()

const store = useScoutStore()
</script>

<template>
  <section
    class="candidate-list"
    aria-labelledby="candidates-heading"
  >
    <h2 id="candidates-heading">
      Candidate cells
    </h2>
    <p class="note">
      Ranked by a relative score (0–1) built from the terms in each card; it isn't a probability.
    </p>
    <ol>
      <li
        v-for="candidate in candidates"
        :key="candidate.cell_id"
        :data-cell-id="candidate.cell_id"
        :class="{
          hovered: store.hoveredCellId === candidate.cell_id,
          selected: store.selectedCellId === candidate.cell_id,
        }"
        @mouseenter="store.hoverCell(candidate.cell_id)"
        @mouseleave="store.hoverCell(null)"
      >
        <button
          type="button"
          :aria-pressed="store.selectedCellId === candidate.cell_id"
          @click="store.selectCell(candidate.cell_id)"
          @focus="store.hoverCell(candidate.cell_id)"
          @blur="store.hoverCell(null)"
        >
          <span
            class="rank"
            :style="{ background: rankColor(candidate.rank), color: rankTextColor(candidate.rank) }"
          >{{ candidate.rank }}</span>
          <span class="county">{{ candidate.evidence.county ?? 'County unknown' }}</span>
          <span class="cell-id">{{ candidate.cell_id }}</span>
          <span class="score">{{ score(candidate.score) }}</span>
        </button>
      </li>
    </ol>
  </section>
</template>

<style scoped>
h2 {
  margin: 0;
  font-size: 0.9rem;
}

.note {
  margin: 0.2rem 0 0.4rem;
  color: #52606d;
  font-size: 0.8rem;
}

ol {
  display: grid;
  gap: 0.15rem;
  margin: 0;
  padding: 0;
  list-style: none;
}

button {
  display: grid;
  grid-template-columns: 1.6rem 1fr auto 2.6rem;
  align-items: center;
  gap: 0.5rem;
  width: 100%;
  padding: 0.3rem 0.4rem;
  border: 1px solid transparent;
  border-radius: 4px;
  background: transparent;
  color: inherit;
  font: inherit;
  font-size: 0.9rem;
  text-align: left;
  cursor: pointer;
}

li.hovered button {
  border-color: #9fb3c8;
  background: #eef2f7;
}

li.selected button {
  border-color: #1f4e79;
  background: #e1e8f0;
}

.rank {
  display: grid;
  place-items: center;
  width: 1.5rem;
  height: 1.5rem;
  border-radius: 3px;
  font-size: 0.8rem;
  font-weight: 700;
}

.cell-id {
  color: #7b8794;
  font-family: ui-monospace, monospace;
  font-size: 0.8rem;
}

.score {
  font-variant-numeric: tabular-nums;
  text-align: right;
}
</style>
