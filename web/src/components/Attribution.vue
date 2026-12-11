<script setup lang="ts">
// The screening-only caveat and the data attributions, visible on every state of the page.
import { CAVEAT, SOURCES } from '../lib/copy'
</script>

<template>
  <footer class="attribution">
    <p class="caveat">
      {{ CAVEAT }}
    </p>
    <ul aria-label="Data sources and licenses">
      <li
        v-for="source in SOURCES"
        :key="source.name"
      >
        <a
          :href="source.url"
          target="_blank"
          rel="noopener"
        >{{ source.name }}</a>,
        <a
          :href="source.licenseUrl"
          target="_blank"
          rel="noopener license"
        >{{ source.license }}</a>. {{ source.credit }}
      </li>
    </ul>
  </footer>
</template>

<style scoped>
.attribution {
  display: grid;
  gap: 0.4rem;
  padding-top: 0.75rem;
  border-top: 1px solid #d5dbe3;
  color: #3e4c59;
  font-size: 0.75rem;
}

.caveat {
  margin: 0;
  font-size: 0.8rem;
  font-weight: 600;
}

ul {
  display: grid;
  gap: 0.25rem;
  margin: 0;
  padding-left: 1rem;
}

a {
  color: #1f4e79;
}
</style>
