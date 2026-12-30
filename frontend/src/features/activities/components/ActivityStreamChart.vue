<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import type {
  ChartInstance,
  ChartRenderOptions,
  ChartSection,
} from '@/composables/useChartProvider'
import type { StreamStat } from '@/features/activities/utils/streams'

import { Card } from '@/components/ui/card'
import { useChartProvider } from '@/composables/useChartProvider'
import { useUnitFormat } from '@/composables/useUnitFormat'
import { useRenderProvidersReady } from '@/providers'

const props = withDefaults(
  defineProps<{
    /** Localized chart title. */
    title: string
    /** Render options for the chart provider. */
    render: ChartRenderOptions
    /** Summary stats shown beneath the chart. */
    stats?: StreamStat[]
    /** The section of the x-axis to shade; none for `null`. */
    section?: ChartSection | null
  }>(),
  { stats: () => [], section: null },
)

const { t } = useI18n()
const { unitLabel } = useUnitFormat()

const ready = useRenderProvidersReady()
const container = ref<HTMLElement | null>(null)
let instance: ChartInstance | null = null

/** Legend swatch colour, taken from the (single) series. */
const swatchColor = computed(() => props.render.series[0]?.color ?? 'var(--color-brand)')

/**
 * Render options with series labels and the axis titles resolved through i18n. `buildStreamChart`
 * stores each metric's i18n *key* as the series label, so the tooltip would
 * otherwise read e.g. `activities.streams.heartRate`. Translating here keeps the
 * stream util pure; `t()` returns non-key strings unchanged, so an
 * already-localized label passes through.
 */
const chartRender = computed<ChartRenderOptions>(() => {
  const { xTitle, xUnit, yTitle } = props.render
  const title = xTitle ? t(xTitle) : undefined
  return {
    ...props.render,
    series: props.render.series.map((series) => ({ ...series, label: t(series.label) })),
    // The axis ticks are unitless, so the title carries the unit: `Distance (km)`.
    xTitle: title && xUnit ? `${title} (${xUnit})` : title,
    yTitle: yTitle ? t(yTitle) : undefined,
  }
})

/** Mounts the chart once the provider is ready and the container exists. */
function mountChart(): void {
  if (instance || !container.value || !ready.value) {
    return
  }
  const { provider } = useChartProvider()
  instance = provider.mount(container.value, chartRender.value)
  if (props.section) {
    instance.highlight(props.section)
  }
}

onMounted(mountChart)
watch(ready, mountChart)
watch(chartRender, (render) => {
  if (!instance) {
    mountChart()
    return
  }
  instance.update(render)
})
watch(
  () => props.section,
  (section) => instance?.highlight(section),
)

onBeforeUnmount(() => {
  instance?.destroy()
  instance = null
})
</script>

<template>
  <!-- min-w-0 lets the chart shrink inside the grid; without it the canvas
       forces the column wider than the viewport on mobile. -->
  <Card class="flex min-w-0 flex-col gap-3">
    <div class="flex items-center gap-2">
      <span
        class="size-2.5 rounded-full"
        :style="{ backgroundColor: swatchColor }"
        aria-hidden="true"
      />
      <h3 class="text-card-heading">{{ title }}</h3>
    </div>
    <div ref="container" class="relative h-56 w-full min-w-0" />
    <dl v-if="props.stats.length > 0" class="flex flex-wrap gap-x-6 gap-y-2">
      <div v-for="stat in props.stats" :key="stat.labelKey">
        <dt class="text-caption">{{ t(stat.labelKey) }}</dt>
        <dd class="text-item-title">
          {{ stat.value
          }}<span v-if="stat.unit" class="ms-1 text-hint font-normal">{{
            unitLabel(stat.unit)
          }}</span>
        </dd>
        <dd v-if="stat.hintKey" class="mt-0.5 max-w-xs text-hint">{{ t(stat.hintKey) }}</dd>
      </div>
    </dl>
  </Card>
</template>
