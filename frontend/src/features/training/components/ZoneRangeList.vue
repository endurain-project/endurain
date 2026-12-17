<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { TrainingSport, ZoneKind, ZonePreset } from '@/features/training/types'
import type { Schemas } from '@/types'

import { useUnitFormat } from '@/composables/useUnitFormat'
import { zoneColor } from '@/features/activities/utils/zones'
import { zoneLabel } from '@/features/training/utils/zoneEdges'
import { formatZoneRange, zoneBounds, zoneUnit } from '@/features/training/utils/zoneFormat'

const props = defineProps<{
  /** The preset the zones are, which gives them its labels and names; `null` for custom edges. */
  preset: ZonePreset | null
  /** What the zones divide. */
  kind: ZoneKind
  /** The sport the zones are for, `null` for all sports; picks the pace unit. */
  sport: TrainingSport | null
  /** The edges between neighbouring zones, ascending, in bpm, watts or metres per second. */
  edges: readonly number[]
  /** The viewer's measurement system. */
  units: Schemas['Units']
}>()

const { t } = useI18n()
const { unitLabel } = useUnitFormat()

/** The unit of every range, shown once above the list. */
const unit = computed(() => zoneUnit(props.kind, props.sport, props.units))

/** Whether the zones carry names, whose label then takes the free width and wraps. */
const hasNames = computed(() => props.preset?.hasZoneNames === true)

/** One zone with its colour and range label. */
const rows = computed(() => {
  const bounds = zoneBounds(props.edges)
  return bounds.map((bound) => ({
    zone: bound.zone,
    ...zoneLabel(props.preset, bound.zone),
    color: zoneColor(bound.zone, bounds.length),
    range: formatZoneRange(props.kind, bound, props.sport, props.units),
  }))
})
</script>

<template>
  <div class="flex flex-col gap-2">
    <p class="text-caption">{{ unitLabel(unit) }}</p>
    <ul class="flex flex-col gap-1.5">
      <li v-for="row in rows" :key="row.zone" class="flex items-center gap-3">
        <span
          class="size-3 shrink-0 rounded-full"
          :style="{ backgroundColor: row.color }"
          aria-hidden="true"
        />
        <span class="text-body" :class="hasNames ? 'min-w-0 flex-1' : 'w-20 shrink-0'">
          {{ t('training.zones.zone', { zone: row.label }) }}
          <span v-if="row.nameKey" class="text-muted-foreground">· {{ t(row.nameKey) }}</span>
        </span>
        <span class="shrink-0 text-meta font-medium whitespace-nowrap text-foreground">{{
          row.range
        }}</span>
      </li>
    </ul>
  </div>
</template>
