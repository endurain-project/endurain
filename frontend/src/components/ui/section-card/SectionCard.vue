<script setup lang="ts">
import { Card } from '@/components/ui/card'

/**
 * A titled card: one section of a page, with the section's own actions beside its title. Its
 * loading, error and empty states go in the default slot, so the title stays in place.
 */
defineProps<{
  /** Section title. */
  title: string
  /** What the section is for. */
  description?: string
}>()
</script>

<template>
  <Card class="flex flex-col gap-3">
    <div class="flex flex-wrap items-start justify-between gap-2">
      <div class="flex min-w-0 flex-col gap-1">
        <h2 class="text-card-heading">{{ title }}</h2>
        <p v-if="description" class="text-body">{{ description }}</p>
      </div>
      <div v-if="$slots.actions" class="flex flex-wrap gap-2">
        <slot name="actions" />
      </div>
    </div>
    <slot />
  </Card>
</template>
