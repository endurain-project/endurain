<script setup lang="ts">
/**
 * The header every page starts with: its only `h1`, what the page is for, and the page's main
 * action on the right (below the title on small screens).
 */
defineProps<{
  /** Page title. */
  title: string
  /** What the page is for. */
  description?: string
}>()
</script>

<template>
  <header class="flex flex-wrap items-center justify-between gap-3">
    <div class="flex min-w-0 flex-col gap-1">
      <h1 class="text-page-title">{{ title }}</h1>
      <p v-if="description" class="text-body">{{ description }}</p>
    </div>
    <div v-if="$slots.actions" class="flex w-full flex-wrap gap-2 *:grow sm:w-auto sm:*:grow-0">
      <slot name="actions" />
    </div>
  </header>
</template>
