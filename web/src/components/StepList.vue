<script setup lang="ts">
// The agent's tool calls in order, collapsed by default: each with its inputs, the cells it kept and its time
// (SPEC.md, Frontend Behavior). A call the model got back with an error shows the message it was sent.

import { computed } from 'vue'

import type { Step } from '../lib/api'
import { stepInput, stepResult, stepTime } from '../lib/format'

const props = defineProps<{ steps: Step[]; open?: boolean }>()

const label = computed(() => (props.steps.length === 1 ? '1 tool call' : `${props.steps.length} tool calls`))
</script>

<template>
  <details
    class="steps"
    :open="open"
  >
    <summary>Steps: {{ label }}</summary>
    <ol v-if="steps.length > 0">
      <li
        v-for="(step, i) in steps"
        :key="i"
        :class="{ failed: step.error }"
      >
        <div class="head">
          <code class="tool">{{ step.tool }}</code>
          <span
            v-if="stepResult(step)"
            class="kept"
          >{{ stepResult(step) }}</span>
          <span class="ms">{{ stepTime(step.ms) }}</span>
        </div>
        <p class="input">
          {{ stepInput(step.input) }}
        </p>
        <p
          v-if="step.error"
          class="error"
        >
          Sent back to the model: {{ step.error }}
        </p>
      </li>
    </ol>
    <p
      v-else
      class="none"
    >
      No tool calls.
    </p>
  </details>
</template>

<style scoped>
.steps {
  font-size: 0.85rem;
}

summary {
  color: #1f4e79;
  font-weight: 600;
  cursor: pointer;
}

ol {
  display: grid;
  gap: 0.4rem;
  margin: 0.4rem 0 0;
  padding-left: 1.4rem;
}

.head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 0.5rem;
}

.tool {
  font-weight: 600;
}

.kept {
  color: #1f2933;
}

.ms {
  margin-left: auto;
  color: #5f6b7a;
  font-variant-numeric: tabular-nums;
}

.input {
  margin: 0.1rem 0 0;
  color: #52606d;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.75rem;
  overflow-wrap: anywhere;
}

.error {
  margin: 0.1rem 0 0;
  padding-left: 0.4rem;
  border-left: 2px solid #1f2933;
  color: #1f2933;
}

.none {
  margin: 0.4rem 0 0;
  color: #5f6b7a;
}
</style>
