<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { GearDetail } from '@/features/gears/types'
import type { Schemas } from '@/types'

import GearBadges from '@/features/gears/components/GearBadges.vue'
import { MetricPill } from '@/components/ui/metric-pill'
import { SectionCard } from '@/components/ui/section-card'
import { useUnitFormat } from '@/composables/useUnitFormat'
import { formatNumber } from '@/utils/formatNumber'
import {
  currencySymbol,
  metersToDisplayDistance,
  splitDuration,
} from '@/features/gears/utils/format'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'

/**
 * The gear-summary card on the gear detail page: status badges, the headline
 * metrics (distance, time, components cost) and the descriptive details list.
 */
const props = defineProps<{
  /** The gear, enriched with the detail endpoint's computed totals. */
  gear: GearDetail
  /** The viewer's measurement system, for distance formatting. */
  units: Schemas['Units']
  /** The viewer's currency, for cost formatting. */
  currency: Schemas['Currency']
}>()

const { t } = useI18n()
const { formatDate } = useDateTimeFormat()
const { unitLabel, duration } = useUnitFormat()

const distanceUnitLabel = computed(() => unitLabel(props.units === 'imperial' ? 'mi' : 'km'))
const totalDistance = computed(() =>
  formatNumber(metersToDisplayDistance(props.gear.totalDistance, props.units), {
    maximumFractionDigits: 1,
  }),
)
const totalTime = computed(() => {
  const { hours, minutes } = splitDuration(props.gear.totalTime)
  return duration(hours, minutes)
})
const componentsCost = computed(
  () =>
    `${currencySymbol(props.currency)}${formatNumber(props.gear.totalComponentsCost, { maximumFractionDigits: 2 })}`,
)
const purchaseValueLabel = computed(() =>
  props.gear.purchaseValue !== null && props.gear.purchaseValue !== undefined
    ? `${currencySymbol(props.currency)}${formatNumber(props.gear.purchaseValue, { maximumFractionDigits: 2 })}`
    : null,
)
const totalCostLabel = computed(() => {
  if (props.gear.purchaseValue === null || props.gear.purchaseValue === undefined) {
    return null
  }
  const total = props.gear.purchaseValue + props.gear.totalComponentsCost
  return `${currencySymbol(props.currency)}${formatNumber(total, { maximumFractionDigits: 2 })}`
})
const acquiredOnLabel = computed(() => {
  return formatDate(props.gear.acquiredOn, 'UTC') || null
})
</script>

<template>
  <SectionCard :title="t('gears.form.title')">
    <GearBadges :gear="gear" />

    <div class="flex flex-wrap gap-3">
      <MetricPill
        :label="t('gears.detail.totalDistance')"
        :value="totalDistance"
        :unit="distanceUnitLabel"
        accent="brand"
      />
      <MetricPill :label="t('gears.detail.totalTime')" :value="totalTime" accent="effort" />
      <MetricPill :label="t('gears.detail.componentsCost')" :value="componentsCost" />
    </div>

    <dl class="grid grid-cols-1 gap-x-6 gap-y-3 sm:grid-cols-2 lg:grid-cols-1">
      <div v-if="gear.brand" class="flex flex-col gap-0.5">
        <dt class="text-hint">{{ t('gears.form.brand') }}</dt>
        <dd class="text-body">{{ gear.brand }}</dd>
      </div>
      <div v-if="gear.model" class="flex flex-col gap-0.5">
        <dt class="text-hint">{{ t('gears.form.model') }}</dt>
        <dd class="text-body">{{ gear.model }}</dd>
      </div>
      <div v-if="acquiredOnLabel" class="flex flex-col gap-0.5">
        <dt class="text-hint">{{ t('gears.form.acquiredOn') }}</dt>
        <dd class="text-body">{{ acquiredOnLabel }}</dd>
      </div>
      <div v-if="purchaseValueLabel" class="flex flex-col gap-0.5">
        <dt class="text-hint">{{ t('gears.form.purchaseValue') }}</dt>
        <dd class="text-body">{{ purchaseValueLabel }}</dd>
      </div>
      <div v-if="totalCostLabel" class="flex flex-col gap-0.5">
        <dt class="text-hint">{{ t('gears.form.totalCost') }}</dt>
        <dd class="text-body">{{ totalCostLabel }}</dd>
      </div>
    </dl>
  </SectionCard>
</template>
