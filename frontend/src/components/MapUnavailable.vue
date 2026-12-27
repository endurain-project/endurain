<script setup lang="ts">
import { EmptyState } from '@/components/ui/empty-state'
</script>

<template>
  <!-- Stands in for a map that cannot be drawn. -->
  <EmptyState
    class="size-full justify-center"
    :title="$t('activities.heatmap.unavailable.title')"
    :description="$t('activities.heatmap.unavailable.description')"
  />
</template>
