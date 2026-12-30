<script setup lang="ts">
import type { HTMLAttributes } from 'vue'

import { cn } from '@/lib/utils'

/**
 * Stands in for a chart, a map or a table whose data the server does not send. The shape is made up and the same for
 * everyone, so it says nothing about the data.
 */
interface Props {
  /** What the area would show: lines, bars, a route or the rows of a table. */
  shape: 'curve' | 'bars' | 'route' | 'rows'
  /** Why the data is missing; left out where the page says it next to the placeholder. */
  message?: string
  class?: HTMLAttributes['class']
}

const props = defineProps<Props>()

/** The lines of each shape in a 400 x 160 box, with the colour of each. */
const LINES = {
  curve: [
    {
      path: 'M0 120C50 116 70 84 120 88S190 60 240 66S330 34 400 40',
      stroke: 'stroke-brand-mid',
    },
    {
      path: 'M0 96C30 60 50 130 90 104S140 30 180 62S230 120 270 84S340 20 400 72',
      stroke: 'stroke-hr',
    },
    {
      path: 'M0 60C40 76 60 40 110 66S170 116 220 94S300 58 340 92S380 106 400 98',
      stroke: 'stroke-info',
    },
  ],
  route: [
    {
      path: 'M70 128C40 96 74 62 116 70S150 26 204 30S262 74 304 52S366 72 340 108S262 104 228 128S120 150 70 128',
      stroke: 'stroke-brand',
    },
  ],
} as const

/** The heights of the bars, left to right. */
const BARS = [54, 0, 92, 36, 70, 0, 118, 44, 0, 84, 60, 104, 0, 72, 128, 40]

/** The widths of a table's cells, row by row. */
const ROWS = [
  [22, 40, 34, 44, 30],
  [14, 46, 40, 36, 42],
  [14, 38, 44, 48, 34],
  [14, 48, 32, 40, 44],
  [14, 42, 46, 34, 38],
]
</script>

<template>
  <div
    data-slot="locked-placeholder"
    :class="cn('relative overflow-hidden rounded-input bg-muted', props.class)"
  >
    <svg
      viewBox="0 0 400 160"
      preserveAspectRatio="none"
      class="absolute inset-0 size-full opacity-50 blur-sm"
      aria-hidden="true"
      focusable="false"
    >
      <template v-if="shape === 'bars'">
        <rect
          v-for="(height, index) in BARS"
          :key="index"
          :x="index * 25 + 5"
          :y="160 - height"
          width="15"
          :height="height"
          class="fill-effort"
        />
      </template>
      <template v-else-if="shape === 'rows'">
        <template v-for="(cells, row) in ROWS" :key="row">
          <rect
            v-for="(width, column) in cells"
            :key="column"
            :x="column * 80 + 12"
            :y="row * 32 + 11"
            :width="width"
            height="10"
            class="fill-muted-foreground"
          />
        </template>
      </template>
      <template v-else>
        <path
          v-for="line in LINES[shape]"
          :key="line.path"
          :d="line.path"
          :class="line.stroke"
          fill="none"
          stroke-width="4"
          stroke-linecap="round"
          vector-effect="non-scaling-stroke"
        />
      </template>
    </svg>
    <div v-if="message" class="relative flex size-full items-center justify-center p-4">
      <p
        class="max-w-sm rounded-input border border-border bg-card px-3 py-2 text-center text-meta text-foreground"
        data-testid="detail-locked"
      >
        {{ message }}
      </p>
    </div>
  </div>
</template>
