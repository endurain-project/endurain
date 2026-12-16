<script setup lang="ts">
import type { HTMLAttributes } from 'vue'
import { computed } from 'vue'
import {
  SliderRange,
  SliderRoot,
  type SliderRootEmits,
  type SliderRootProps,
  SliderThumb,
  SliderTrack,
  useForwardPropsEmits,
} from 'reka-ui'

import { cn } from '@/lib/utils'

/**
 * Horizontal range slider (shadcn-vue, backed by reka-ui) with one thumb per
 * model value. Keyboard support (arrows, Home/End, Page Up/Down) comes from
 * reka-ui.
 */
const props = defineProps<
  SliderRootProps & {
    /** Accessible name of each thumb, required since the slider has no visible label of its own. */
    thumbLabel: string
    /** Extra classes for the root. */
    class?: HTMLAttributes['class']
  }
>()
const emits = defineEmits<SliderRootEmits>()

const delegatedProps = computed(() => {
  const { class: _class, thumbLabel: _thumbLabel, ...delegated } = props
  return delegated
})

const forwarded = useForwardPropsEmits(delegatedProps, emits)
</script>

<template>
  <SliderRoot
    v-slot="{ modelValue }"
    data-slot="slider"
    v-bind="forwarded"
    :class="
      cn(
        'relative flex w-full touch-none select-none items-center data-[disabled]:opacity-50',
        props.class,
      )
    "
  >
    <SliderTrack
      data-slot="slider-track"
      class="relative h-1.5 w-full grow overflow-hidden rounded-full bg-muted"
    >
      <SliderRange data-slot="slider-range" class="absolute h-full bg-primary" />
    </SliderTrack>
    <SliderThumb
      v-for="(_, index) in modelValue"
      :key="index"
      data-slot="slider-thumb"
      :aria-label="thumbLabel"
      class="block size-4 shrink-0 rounded-full border border-primary bg-background shadow-sm outline-none transition-shadow hover:ring-4 hover:ring-ring/50 focus-visible:ring-4 focus-visible:ring-ring/50 data-[disabled]:pointer-events-none"
    />
  </SliderRoot>
</template>
