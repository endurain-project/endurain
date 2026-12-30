<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import { ErrorState } from '@/components/ui/error-state'
import { SectionCard } from '@/components/ui/section-card'
import { Skeleton } from '@/components/ui/skeleton'

/** Stands in for a health chart, under the same title, while its data loads or after that failed. */
defineProps<{
  /** The title of the chart. */
  title: string
  /** Whether the chart's data could not be read. */
  isError: boolean
}>()

const emit = defineEmits<{
  /** The user asked to read the chart's data again. */
  retry: []
}>()

const { t } = useI18n()
</script>

<template>
  <SectionCard :title="title">
    <ErrorState
      v-if="isError"
      :title="t('health.chartError')"
      :retry-label="t('app.error.retry')"
      @retry="emit('retry')"
    />
    <Skeleton v-else class="h-56 w-full rounded-input" aria-busy="true" />
  </SectionCard>
</template>
