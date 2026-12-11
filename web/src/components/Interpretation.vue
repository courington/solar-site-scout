<script setup lang="ts">
// How the agent read the question: the area, the constraints it applied and what it couldn't evaluate.
// It comes before the candidates so the reader knows what the ranking answers (SPEC.md, Frontend Behavior).
import type { Interpretation } from '../lib/api'

defineProps<{ interpretation: Interpretation }>()
</script>

<template>
  <section
    class="interpretation"
    aria-labelledby="interpretation-heading"
  >
    <h2 id="interpretation-heading">
      How the question was read
    </h2>
    <dl>
      <dt>Area</dt>
      <dd>{{ interpretation.area }}</dd>
      <dt>Constraints</dt>
      <dd>
        <ul v-if="interpretation.constraints.length > 0">
          <li
            v-for="constraint in interpretation.constraints"
            :key="constraint"
          >
            {{ constraint }}
          </li>
        </ul>
        <span v-else>None applied</span>
      </dd>
      <template v-if="interpretation.not_evaluated.length > 0">
        <dt>Not evaluated</dt>
        <dd>
          <ul>
            <li
              v-for="item in interpretation.not_evaluated"
              :key="item"
            >
              {{ item }}
            </li>
          </ul>
        </dd>
      </template>
    </dl>
  </section>
</template>

<style scoped>
.interpretation {
  padding: 0.6rem 0.75rem;
  border: 1px solid #d5dbe3;
  border-radius: 4px;
  background: #fff;
  font-size: 0.9rem;
}

h2 {
  margin: 0 0 0.4rem;
  font-size: 0.9rem;
}

dl {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 0.25rem 0.75rem;
  margin: 0;
}

dt {
  color: #52606d;
}

dd {
  margin: 0;
}

ul {
  margin: 0;
  padding-left: 1rem;
}
</style>
