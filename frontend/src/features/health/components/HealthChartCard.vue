<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { HealthChartBucket } from '@/features/health/types'

import { SectionCard } from '@/components/ui/section-card'

const props = defineProps<{
  /** The title of the chart. */
  title: string
  /** The span each bar aggregates; the description explains any span longer than a day. */
  bucket: HealthChartBucket
}>()

const { t } = useI18n()

const description = computed(() =>
  props.bucket === 'day' ? undefined : t(`health.chartBucket.${props.bucket}`),
)
</script>

<template>
  <SectionCard class="min-w-0" :title="title" :description="description">
    <!-- The metric's canvas container is provided by the parent chart. -->
    <slot />
  </SectionCard>
</template>
