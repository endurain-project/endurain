<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { ActivitySummary, TrimPreview } from '@/features/activities/types'
import type { Units } from '@/features/activities/utils/format'
import type { MetricTile, MetricVisibility } from '@/features/activities/utils/metrics'

import { MetricPill } from '@/components/ui/metric-pill'
import { useUnitFormat } from '@/composables/useUnitFormat'
import { withTrimPreview } from '@/features/activities/utils/trim'
import { buildActivityMetrics } from '@/features/activities/utils/metrics'

const props = defineProps<{
  activity: ActivitySummary
  units: Units
  visibility: MetricVisibility
  /**
   * What the activity would say about itself for a stretch an open trim strip is drafting, which the
   * tiles then read in place of the activity's own figures. `null` reads the activity as it stands.
   */
  trimPreview?: TrimPreview | null
}>()

const { t } = useI18n()
const { unitLabel, formatMetric } = useUnitFormat()

const tiles = computed(() =>
  buildActivityMetrics(
    withTrimPreview(props.activity, props.trimPreview ?? null),
    props.units,
    props.visibility,
  ),
)

/** The note under a tile's value, or nothing for a tile without one. */
function hint(tile: MetricTile): string | undefined {
  return tile.hintKey
    ? t(tile.hintKey, { length: tile.hintLength ? formatMetric(tile.hintLength) : '' })
    : undefined
}
</script>

<template>
  <div class="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-3">
    <MetricPill
      v-for="tile in tiles"
      :key="tile.key"
      :label="t(tile.labelKey)"
      :value="tile.value"
      :unit="tile.unit ? unitLabel(tile.unit) : undefined"
      :accent="tile.accent"
      :hint="hint(tile)"
      class=""
    />
  </div>
</template>
