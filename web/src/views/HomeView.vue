<script setup lang="ts">
// The one page: the question and results in a left panel, the map filling the rest (SPEC.md, Frontend Behavior).
// An answer reads top to bottom: how the question was read, the summary, the candidates, the open card,
// the answer's caveats, then the steps and the usage line. The caveat and attributions show in every state.

import { nextTick, onMounted, ref, watch } from 'vue'

import AccessKey from '../components/AccessKey.vue'
import Attribution from '../components/Attribution.vue'
import CandidateList from '../components/CandidateList.vue'
import ErrorNotice from '../components/ErrorNotice.vue'
import EvidenceCard from '../components/EvidenceCard.vue'
import Interpretation from '../components/Interpretation.vue'
import QuestionBox from '../components/QuestionBox.vue'
import ScoutMap from '../components/ScoutMap.vue'
import StepList from '../components/StepList.vue'
import UsageLine from '../components/UsageLine.vue'
import { useScoutStore } from '../stores/scout'

const store = useScoutStore()

const cardSlot = ref<HTMLElement | null>(null)

onMounted(() => {
  void store.loadExamples()
})

// A cell picked on the map may be far down the list: bring its card into view.
watch(
  () => store.selectedEvidence,
  async (evidence) => {
    if (!evidence) return
    await nextTick()
    cardSlot.value?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
  },
)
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
      <AccessKey />

      <ErrorNotice
        v-if="store.status === 'error' && store.error"
        :error="store.error"
        :has-key="store.hasAccessKey"
      />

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
        <Interpretation :interpretation="store.response.answer.interpretation" />
        <p class="summary">
          {{ store.response.answer.summary }}
        </p>
        <CandidateList
          v-if="store.candidates.length > 0"
          :candidates="store.candidates"
        />
        <p v-else>
          No candidate cells met every constraint.
        </p>
        <div ref="cardSlot">
          <EvidenceCard
            v-if="store.selectedEvidence"
            :evidence="store.selectedEvidence"
            :candidate="store.selectedCandidate"
            @close="store.selectCell(null)"
          />
          <p
            v-else-if="store.inspectedError"
            class="error"
            role="alert"
          >
            That cell's evidence didn't load: {{ store.inspectedError.message }}
          </p>
        </div>
        <ul
          v-if="store.response.answer.caveats.length > 0"
          class="caveats"
          aria-label="Caveats for this answer"
        >
          <li
            v-for="caveat in store.response.answer.caveats"
            :key="caveat"
          >
            {{ caveat }}
          </li>
        </ul>
        <StepList :steps="store.response.steps" />
        <UsageLine
          :usage="store.response.usage"
          :cached="store.isCached"
          :trace-id="store.response.trace_id"
          :show-trace="store.askedWithKey"
        />
      </section>

      <EvidenceCard
        v-if="!store.response && store.selectedEvidence"
        :evidence="store.selectedEvidence"
        :candidate="null"
        @close="store.selectCell(null)"
      />
      <p
        v-else-if="!store.response && store.inspectedError"
        class="error"
        role="alert"
      >
        That cell's evidence didn't load: {{ store.inspectedError.message }}
      </p>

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

.caveats {
  margin: 0;
  padding-left: 1rem;
  color: #3e4c59;
  font-size: 0.8rem;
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
