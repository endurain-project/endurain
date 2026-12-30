<script setup lang="ts">
import RecordIcon from '@/features/activities/components/RecordIcon.vue'
import { cn } from '@/lib/utils'

/** The mark on a map of where an activity took a place in a record. */
defineProps<{
  /** The place, 1 to 3. */
  rank: number
}>()
</script>

<template>
  <span
    :class="
      cn(
        'flex size-7 items-center justify-center rounded-full border-2 bg-card',
        rank === 1 ? 'border-goal' : 'border-muted-foreground',
      )
    "
    aria-hidden="true"
    data-testid="record-pin"
  >
    <RecordIcon :rank="rank" class="size-4" />
  </span>
</template>
