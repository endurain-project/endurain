<script setup lang="ts">
import { Image } from '@/components/ui/image'

/** The mark on a map of where a photo was taken. */
defineProps<{
  /** The photo's address. */
  url: string
}>()
</script>

<template>
  <Image
    :src="url"
    alt=""
    class="size-7 rounded-full border-2 border-card bg-muted object-cover"
    data-testid="photo-pin"
  />
</template>
