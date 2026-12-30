<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { LoaderCircle } from '@lucide/vue'

import { Button } from '@/components/ui/button'

/** The button below a list that reads its next page. It keeps its label while that loads. */
defineProps<{
  /** Whether the next page is loading. */
  pending: boolean
}>()

const emit = defineEmits<{
  /** The user asked for the next page. */
  load: []
}>()

const { t } = useI18n()
</script>

<template>
  <Button
    type="button"
    variant="outline"
    size="sm"
    class="self-center"
    :disabled="pending"
    @click="emit('load')"
  >
    <LoaderCircle v-if="pending" class="size-4 animate-spin" aria-hidden="true" />
    {{ t('app.loadMore') }}
  </Button>
</template>
