<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { ChevronLeft, ChevronRight } from '@lucide/vue'

import { Button } from '@/components/ui/button'

/** Previous and next buttons around the picker of a period, which goes in the slot. */
defineProps<{
  /** Whether the period reaches the present, so there is no next one. */
  atLatest: boolean
}>()

const emit = defineEmits<{
  previous: []
  next: []
}>()

const { t } = useI18n()
</script>

<template>
  <div class="flex items-end gap-2">
    <Button
      variant="outline"
      size="icon"
      :aria-label="t('summary.period.previous')"
      @click="emit('previous')"
    >
      <ChevronLeft class="size-4" aria-hidden="true" />
    </Button>
    <slot />
    <Button
      variant="outline"
      size="icon"
      :disabled="atLatest"
      :aria-label="t('summary.period.next')"
      @click="emit('next')"
    >
      <ChevronRight class="size-4" aria-hidden="true" />
    </Button>
  </div>
</template>
