<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import { RouterLink, useRouter } from 'vue-router'
import { ArrowLeft } from '@lucide/vue'

import { Button } from '@/components/ui/button'

/** The link above the title of a page that leads back to where it is opened from. */
const props = defineProps<{
  /** The page to go back to. */
  to: RouteLocationRaw
  /** The text of the link. */
  label: string
  /**
   * For a page opened from many places: returns to the page of Endurain that was open before, and
   * to `to` when there is none, as for a link opened from elsewhere.
   */
  previous?: boolean
}>()

const router = useRouter()

/** Returns to the previous page of Endurain; the router keeps it in the state of the history entry. */
function goBack(): void {
  if (window.history.state?.back) {
    router.back()
  } else {
    void router.push(props.to)
  }
}
</script>

<template>
  <Button v-if="previous" variant="ghost" size="sm" class="self-start" @click="goBack">
    <ArrowLeft class="size-4" aria-hidden="true" />
    {{ label }}
  </Button>
  <Button v-else as-child variant="ghost" size="sm" class="self-start">
    <RouterLink :to="to">
      <ArrowLeft class="size-4" aria-hidden="true" />
      {{ label }}
    </RouterLink>
  </Button>
</template>
