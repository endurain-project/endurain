<script setup lang="ts">
import { LoaderCircle } from '@lucide/vue'

import { Button } from '@/components/ui/button'

/**
 * The submit button of a form on a page (a dialog has its own in `FormDialog`). While the submit
 * is in flight it shows a spinner and keeps its label.
 */
defineProps<{
  /** Whether the submit is in flight. */
  pending?: boolean
  /** Whether the form cannot be submitted as it is. */
  disabled?: boolean
}>()
</script>

<template>
  <Button type="submit" class="w-full self-start sm:w-auto" :disabled="pending || disabled">
    <LoaderCircle v-if="pending" class="size-4 animate-spin" aria-hidden="true" />
    <slot />
  </Button>
</template>
