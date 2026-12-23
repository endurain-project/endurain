<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import { useUnitFormat } from '@/composables/useUnitFormat'

const props = defineProps<{
  /** The whole percentage of the file sent; at 100 the server checks the file. */
  percent: number
}>()

const { t } = useI18n()
const { percent: formatPercent } = useUnitFormat()

const step = computed(() => t(props.percent < 100 ? 'app.upload.uploading' : 'app.upload.checking'))
</script>

<template>
  <div class="flex flex-col gap-1">
    <div class="flex justify-between gap-3 text-hint">
      <span role="status">{{ step }}</span>
      <span v-if="percent < 100" class="tabular-nums" aria-hidden="true">{{
        formatPercent(percent)
      }}</span>
    </div>
    <div
      class="h-2 overflow-hidden rounded-full bg-muted"
      role="progressbar"
      :aria-label="step"
      :aria-valuenow="percent"
      aria-valuemin="0"
      aria-valuemax="100"
    >
      <div
        class="h-full rounded-full bg-brand-mid transition-[width]"
        :style="{ width: `${percent}%` }"
      />
    </div>
    <p class="text-hint">{{ t('app.upload.keepOpen') }}</p>
  </div>
</template>
