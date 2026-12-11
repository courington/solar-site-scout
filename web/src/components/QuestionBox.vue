<script setup lang="ts">
// The question box, the running spinner with elapsed seconds, and the example questions.
// An example shows its stored answer at once and costs nothing (SPEC.md, Frontend Behavior).

import { computed, onBeforeUnmount, ref, watch } from 'vue'

import { QUESTION_MAX_CHARS, QUESTION_MIN_CHARS } from '../lib/api'
import { elapsed } from '../lib/format'
import { useScoutStore } from '../stores/scout'

const TICK_MS = 250

const store = useScoutStore()
const now = ref(Date.now())
let timer: ReturnType<typeof setInterval> | null = null

const length = computed(() => store.question.trim().length)
const running = computed(() => store.status === 'running')
const elapsedText = computed(() => elapsed(store.startedAt === null ? 0 : now.value - store.startedAt))
const hint = computed(() => {
  if (store.questionTooLong) return `${length.value} of ${QUESTION_MAX_CHARS} characters: shorten the question.`
  if (length.value > 0 && store.questionTooShort) return `At least ${QUESTION_MIN_CHARS} characters.`
  return `${length.value} of ${QUESTION_MAX_CHARS} characters`
})

function stopTimer(): void {
  if (timer !== null) clearInterval(timer)
  timer = null
}

watch(running, (isRunning) => {
  stopTimer()
  if (!isRunning) return
  now.value = Date.now()
  timer = setInterval(() => (now.value = Date.now()), TICK_MS)
})

onBeforeUnmount(stopTimer)

function onEnter(event: KeyboardEvent): void {
  // Enter asks; Shift+Enter adds a line.
  if (event.shiftKey || event.isComposing) return
  event.preventDefault()
  void store.ask()
}
</script>

<template>
  <section class="question-box">
    <form @submit.prevent="store.ask()">
      <label for="question">Ask about land in Colorado</label>
      <textarea
        id="question"
        v-model="store.question"
        rows="3"
        placeholder="Find flat, unforested land within 10 km of existing development in eastern Colorado."
        :aria-describedby="'question-hint'"
        @keydown.enter="onEnter"
      />
      <div class="row">
        <span
          id="question-hint"
          class="hint"
          :class="{ warn: store.questionTooLong }"
        >{{ hint }}</span>
        <button
          type="submit"
          :disabled="!store.canAsk"
        >
          Ask
        </button>
      </div>
    </form>

    <p
      v-if="running"
      class="running"
      role="status"
    >
      <span
        class="spinner"
        aria-hidden="true"
      />
      Screening… <span class="elapsed">{{ elapsedText }}</span>
    </p>

    <section
      v-if="store.examples.length > 0"
      class="examples"
      aria-labelledby="examples-heading"
    >
      <h2 id="examples-heading">
        Or open an example answer (no cost)
      </h2>
      <ul>
        <li
          v-for="example in store.examples"
          :key="example.question"
        >
          <button
            type="button"
            class="example"
            @click="store.showExample(example)"
          >
            {{ example.question }}
          </button>
        </li>
      </ul>
    </section>
  </section>
</template>

<style scoped>
.question-box {
  display: grid;
  gap: 0.75rem;
}

form {
  display: grid;
  gap: 0.4rem;
}

label {
  font-weight: 600;
}

textarea {
  width: 100%;
  padding: 0.5rem;
  border: 1px solid #b8c0cc;
  border-radius: 4px;
  font: inherit;
  resize: vertical;
}

.row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
}

.hint {
  color: #5f6b7a;
  font-size: 0.85rem;
}

.hint.warn {
  color: #1f2933;
  font-weight: 600;
}

button[type='submit'] {
  padding: 0.4rem 1.2rem;
  border: 0;
  border-radius: 4px;
  background: #1f4e79;
  color: #fff;
  font: inherit;
  cursor: pointer;
}

button[type='submit']:disabled {
  background: #9aa5b1;
  cursor: not-allowed;
}

.running {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  margin: 0;
}

.spinner {
  width: 1rem;
  height: 1rem;
  border: 2px solid #b8c0cc;
  border-top-color: #1f4e79;
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}

@media (prefers-reduced-motion: reduce) {
  .spinner {
    animation-duration: 3s;
  }
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

.elapsed {
  font-variant-numeric: tabular-nums;
}

.examples h2 {
  margin: 0 0 0.4rem;
  font-size: 0.9rem;
  font-weight: 600;
}

.examples ul {
  display: grid;
  gap: 0.4rem;
  margin: 0;
  padding: 0;
  list-style: none;
}

.example {
  width: 100%;
  padding: 0.45rem 0.6rem;
  border: 1px solid #b8c0cc;
  border-radius: 4px;
  background: #fff;
  color: #1f2933;
  font: inherit;
  font-size: 0.9rem;
  text-align: left;
  cursor: pointer;
}

.example:hover,
.example:focus-visible {
  border-color: #1f4e79;
}
</style>
