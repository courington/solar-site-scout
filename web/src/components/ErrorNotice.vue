<script setup lang="ts">
// A failed live question: what happened and what to do next (lib/errors.ts). A question stopped at a cap
// also shows the steps it took and its usage so far, which the backend sends with the error.

import { computed } from 'vue'

import type { ApiError } from '../lib/api'
import { errorNotice } from '../lib/errors'
import { usageLine } from '../lib/format'
import StepList from './StepList.vue'

const props = defineProps<{ error: ApiError; hasKey: boolean }>()

const notice = computed(() => errorNotice(props.error, props.hasKey))
const steps = computed(() => props.error.body?.steps ?? [])
const usage = computed(() => props.error.body?.usage ?? null)
</script>

<template>
  <div
    class="error-notice"
    role="alert"
    :data-code="error.code ?? error.status"
  >
    <p class="title">
      {{ notice.title }}
    </p>
    <p>{{ notice.message }}</p>
    <p
      v-if="notice.next"
      class="next"
    >
      {{ notice.next }}
    </p>
    <StepList
      v-if="steps.length > 0"
      :steps="steps"
    />
    <p
      v-if="usage"
      class="usage"
    >
      So far: {{ usageLine(usage) }}
    </p>
  </div>
</template>

<style scoped>
.error-notice {
  display: grid;
  gap: 0.3rem;
  padding: 0.6rem 0.75rem;
  border-left: 3px solid #1f2933;
  background: #eef1f5;
}

p {
  margin: 0;
}

.title {
  font-weight: 600;
}

.next {
  color: #3e4c59;
}

.usage {
  color: #5f6b7a;
  font-size: 0.8rem;
}
</style>
