<script setup lang="ts">
import { Medal, Trophy } from '@lucide/vue'

/** The icon of a place an activity took in a record. It says nothing on its own: the place is written beside it. */
defineProps<{
  /** The place, 1 to 3. */
  rank: number
}>()
</script>

<template>
  <Trophy v-if="rank === 1" class="text-goal" aria-hidden="true" />
  <Medal v-else class="text-muted-foreground" aria-hidden="true" />
</template>
