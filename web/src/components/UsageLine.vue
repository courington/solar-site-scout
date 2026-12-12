<script setup lang="ts">
// The usage line under an answer, "$0.006 · 6.4 s · Haiku 5.5", and the trace link (SPEC.md, Frontend Behavior).
// A cached example's line is what the stored run cost; showing it again costs nothing.
// The trace link appears only on a live answer asked with an access key, and only when VITE_LOGFIRE_URL is set.

import { computed } from 'vue'

import type { Usage } from '../lib/api'
import { usageLine } from '../lib/format'
import { traceUrl } from '../lib/trace'

const props = defineProps<{
  usage: Usage
  cached: boolean
  traceId: string | null
  showTrace: boolean
}>()

const line = computed(() => usageLine(props.usage))
const trace = computed(() =>
  props.showTrace && !props.cached ? traceUrl(import.meta.env.VITE_LOGFIRE_URL, props.traceId) : null,
)
</script>

<template>
  <p
    class="usage"
    aria-label="Usage"
  >
    <span v-if="cached">Stored run: </span>{{ line }}
    <template v-if="trace">
      ·
      <a
        :href="trace"
        target="_blank"
        rel="noopener noreferrer"
      >trace</a>
    </template>
  </p>
</template>

<style scoped>
.usage {
  margin: 0;
  color: #5f6b7a;
  font-size: 0.8rem;
  font-variant-numeric: tabular-nums;
}

a {
  color: #1f4e79;
}
</style>
