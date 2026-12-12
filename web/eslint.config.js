import { defineConfigWithVueTs, vueTsConfigs } from '@vue/eslint-config-typescript'
import pluginVue from 'eslint-plugin-vue'

export default defineConfigWithVueTs(
  { ignores: ['dist/**', 'node_modules/**', 'e2e/**', 'demo/**', 'playwright-report/**', 'test-results/**'] },
  pluginVue.configs['flat/recommended'],
  vueTsConfigs.recommendedTypeChecked,
  {
    // SPEC.md names the component files; Attribution.vue and Interpretation.vue are one word.
    rules: { 'vue/multi-word-component-names': ['error', { ignores: ['Attribution', 'Interpretation'] }] },
  },
)
