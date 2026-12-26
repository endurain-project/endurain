<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import { EmptyState } from '@/components/ui/empty-state'

/**
 * The empty state of a health list. When older records are not served, it says for which days there are none
 * instead of that there are none at all.
 */
defineProps<{
  /** The heading when the whole interval is served. */
  title: string
  /** The supporting copy when the whole interval is served. */
  description: string
  /** How many days back health data is served, or `null` when the whole interval is. */
  detailDays: number | null
}>()

const { t } = useI18n()
</script>

<template>
  <EmptyState
    :title="
      detailDays === null ? title : t('health.emptyDetailDays', { count: detailDays }, detailDays)
    "
    :description="
      detailDays === null ? description : t('health.detailDays', { count: detailDays }, detailDays)
    "
  >
    <template #icon><slot name="icon" /></template>
    <template v-if="$slots.action" #action><slot name="action" /></template>
  </EmptyState>
</template>
