<script setup lang="ts">
// "Have an access key?": a key raises the hourly limit (SPEC.md, Deployment and Spend Control).
// It is kept in sessionStorage for this tab only, sent as X-Access-Key on live questions, and never shown back.

import { ref } from 'vue'

import { useScoutStore } from '../stores/scout'

const store = useScoutStore()
const draft = ref('')

function save(): void {
  if (!draft.value.trim()) return
  store.setAccessKey(draft.value)
  draft.value = ''
}

function clear(): void {
  store.setAccessKey('')
  draft.value = ''
}
</script>

<template>
  <details
    class="access-key"
    :open="store.hasAccessKey"
  >
    <summary>Have an access key?</summary>
    <div
      v-if="store.hasAccessKey"
      class="row"
    >
      <span role="status">An access key is set for this tab.</span>
      <button
        type="button"
        @click="clear"
      >
        Clear key
      </button>
    </div>
    <form
      v-else
      class="row"
      @submit.prevent="save"
    >
      <label
        for="access-key"
        class="visually-hidden"
      >Access key</label>
      <input
        id="access-key"
        v-model="draft"
        type="password"
        autocomplete="off"
        spellcheck="false"
        placeholder="ssk_…"
      >
      <button
        type="submit"
        :disabled="!draft.trim()"
      >
        Use key
      </button>
    </form>
    <p class="note">
      A key raises the limit on live questions. It stays in this tab only and goes when the tab closes.
    </p>
  </details>
</template>

<style scoped>
.access-key {
  font-size: 0.85rem;
}

summary {
  color: #1f4e79;
  cursor: pointer;
}

.row {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  margin-top: 0.4rem;
}

input {
  flex: 1;
  min-width: 0;
  padding: 0.3rem 0.4rem;
  border: 1px solid #b8c0cc;
  border-radius: 4px;
  font: inherit;
}

button {
  padding: 0.3rem 0.7rem;
  border: 1px solid #1f4e79;
  border-radius: 4px;
  background: #fff;
  color: #1f4e79;
  font: inherit;
  cursor: pointer;
}

button:disabled {
  border-color: #9aa5b1;
  color: #9aa5b1;
  cursor: not-allowed;
}

.note {
  margin: 0.3rem 0 0;
  color: #5f6b7a;
}

.visually-hidden {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
</style>
