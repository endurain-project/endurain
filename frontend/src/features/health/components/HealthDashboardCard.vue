<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import { ArrowDown, ArrowUp } from '@lucide/vue'

import { Card } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Sparkline } from '@/components/ui/sparkline'

/**
 * A single health dashboard metric card. Its title links to the metric's zone. Shows the metric
 * value (or a "no data" label), an optional trend line, and a footer with one of three shapes: a
 * progress bar towards the target, a target comparison (an up/down arrow plus the target value),
 * or a "no target" hint when `noTargetLabel` is supplied, otherwise free-form `footerText`. An
 * `action` slot beside the title holds a quick action such as logging a value.
 */
interface Props {
  /** The metric label shown at the top of the card. */
  title: string
  /** The route name of the zone the title links to. */
  zone: string
  /** The formatted metric value, or `null` when there is no data. */
  value: string | null
  /** Label shown in place of the value when it is `null`. */
  noDataLabel: string
  /** Whether the metric is still loading (shows a skeleton). */
  isLoading?: boolean
  /** Optional secondary line beneath the value. */
  subtitle?: string | null
  /** The recent daily values, oldest first, drawn as a trend line; `null` for none. */
  trend?: readonly (number | null)[] | null
  /** The formatted target value (target mode), or `null` when none is set. */
  targetDisplayValue?: string | null
  /** Hint shown when no target is set; its presence enables target mode. */
  noTargetLabel?: string | null
  /** How much of the target is reached (1 is the target), shown as a bar in place of the arrow. */
  progress?: number | null
  /** Free-form footer text (text mode, when `noTargetLabel` is absent). */
  footerText?: string | null
  /** Arrow direction comparing the value against its target. */
  arrowDirection?: 'up' | 'down' | null
}

const props = withDefaults(defineProps<Props>(), {
  isLoading: false,
  subtitle: null,
  trend: null,
  targetDisplayValue: null,
  noTargetLabel: null,
  progress: null,
  footerText: null,
  arrowDirection: null,
})

/** Target mode is active when a "no target" label is provided. */
const isTargetMode = computed(() => props.noTargetLabel !== null && props.noTargetLabel !== '')

/** The progress as a whole percentage, capped at the target. */
const progressPct = computed(() =>
  props.progress === null ? null : Math.round(Math.min(Math.max(props.progress, 0), 1) * 100),
)

/** Whether the trend has a value to draw. */
const hasTrend = computed(() => props.trend?.some((value) => value !== null) ?? false)
</script>

<template>
  <Card class="flex flex-col gap-2">
    <div class="flex items-start justify-between gap-2">
      <RouterLink
        :to="{ name: zone }"
        class="text-caption hover:text-foreground hover:underline focus-visible:underline focus-visible:outline-none"
      >
        {{ title }}
      </RouterLink>
      <slot name="action" />
    </div>

    <Skeleton v-if="isLoading" class="h-7 w-24" />
    <p v-else-if="value !== null" class="text-metric font-medium text-foreground">{{ value }}</p>
    <p v-else class="text-body">{{ noDataLabel }}</p>

    <p v-if="subtitle && !isLoading" class="text-hint">{{ subtitle }}</p>

    <Sparkline v-if="hasTrend && trend && !isLoading" :values="trend" />

    <!-- Footer: progress towards the target, target comparison (arrow + target) or free text. -->
    <div v-if="!isLoading" class="mt-auto pt-1">
      <template v-if="isTargetMode">
        <div
          v-if="targetDisplayValue && progressPct !== null"
          class="flex flex-col gap-1"
          data-testid="target-progress"
        >
          <div
            class="h-2 overflow-hidden rounded-full bg-muted"
            role="progressbar"
            :aria-label="title"
            :aria-valuenow="progressPct"
            aria-valuemin="0"
            aria-valuemax="100"
          >
            <div
              class="h-full rounded-full bg-brand-mid transition-[width]"
              :style="{ width: `${progressPct}%` }"
            />
          </div>
          <span class="text-hint">{{ targetDisplayValue }}</span>
        </div>
        <span v-else-if="targetDisplayValue" class="flex items-center gap-1 text-hint">
          <component
            :is="arrowDirection === 'down' ? ArrowDown : ArrowUp"
            v-if="arrowDirection"
            class="size-3.5 shrink-0"
            :class="arrowDirection === 'up' ? 'text-goal' : 'text-muted-foreground'"
            aria-hidden="true"
          />
          {{ targetDisplayValue }}
        </span>
        <span v-else class="text-hint">{{ noTargetLabel }}</span>
      </template>
      <span v-else-if="footerText" class="text-hint">{{ footerText }}</span>
    </div>
  </Card>
</template>
