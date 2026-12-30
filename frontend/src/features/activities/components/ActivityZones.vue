<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { ZoneBucket } from '@/features/activities/types'

import { useUnitFormat } from '@/composables/useUnitFormat'
import { formatHmsDuration } from '@/features/activities/utils/format'
import { zoneColor } from '@/features/activities/utils/zones'

const props = defineProps<{
  /** Ordered zone buckets, zone 1 first. */
  zones: ZoneBucket[]
  /** Formats a zone's range label (e.g. `120 - 139`); an empty label hides the line. */
  formatRange: (zone: ZoneBucket) => string
}>()

const { t } = useI18n()
const { percent } = useUnitFormat()

const ranges = computed(() => props.zones.map((zone) => props.formatRange(zone)))

/** Clamps a percentage to the 0–100 range for the bar width. */
function barWidth(percent: number): string {
  return `${Math.min(100, Math.max(0, percent))}%`
}
</script>

<template>
  <div class="flex flex-col gap-2.5">
    <div v-for="(zone, index) in zones" :key="zone.zone" class="flex items-center gap-3">
      <div class="w-24 shrink-0">
        <p class="text-meta font-medium text-foreground">
          {{ t('activities.zones.zone') }} {{ zone.zone }}
        </p>
        <p v-if="ranges[index]" class="text-caption">{{ ranges[index] }}</p>
      </div>
      <div
        class="h-2.5 flex-1 overflow-hidden rounded-full bg-muted"
        role="progressbar"
        :aria-valuenow="Math.round(zone.percent)"
        aria-valuemin="0"
        aria-valuemax="100"
      >
        <div
          class="h-full rounded-full"
          :style="{
            width: barWidth(zone.percent),
            backgroundColor: zoneColor(zone.zone, zones.length),
          }"
        />
      </div>
      <div class="w-20 shrink-0 text-right">
        <p class="text-meta font-medium text-foreground">{{ percent(zone.percent) }}</p>
        <p v-if="zone.timeSeconds > 0" class="text-caption">
          {{ formatHmsDuration(zone.timeSeconds) }}
        </p>
      </div>
    </div>
  </div>
</template>
