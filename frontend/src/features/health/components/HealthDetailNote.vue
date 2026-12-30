<script setup lang="ts">
import { useI18n } from 'vue-i18n'

/** Says how far back the health data of the account is served; nothing when that is the whole interval. */
defineProps<{
  /** How many days back it is served, or `null` when the whole interval is. */
  detailDays: number | null
}>()

const { t } = useI18n()
</script>

<template>
  <p
    v-if="detailDays !== null"
    class="text-meta text-muted-foreground"
    data-testid="health-detail-days"
  >
    {{ t('health.detailDays', { count: detailDays }, detailDays) }}
  </p>
</template>
