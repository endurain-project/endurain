<script setup lang="ts">
import type { HealthDataSource } from '@/features/health/types'

import { INTEGRATION_LOGOS } from '@/constants/integrationLogos'

/** The name of a health data source, with the provider's logo when it has one. */
defineProps<{
  /** What kind of source it is. */
  kind: HealthDataSource['kind']
  /** The source's name. */
  label: string
}>()
</script>

<template>
  <span class="inline-flex min-w-0 items-center gap-1">
    <img
      v-if="kind === 'garmin'"
      :src="INTEGRATION_LOGOS.garminApp"
      alt=""
      class="size-4 shrink-0"
    />
    <span class="truncate">{{ label }}</span>
  </span>
</template>
