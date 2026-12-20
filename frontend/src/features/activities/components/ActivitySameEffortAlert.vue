<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'

import { Alert } from '@/components/ui/alert'

defineProps<{
  /** The activity the server found to be the same effort. */
  activityId: string
}>()

const emit = defineEmits<{
  /** The link to the existing activity was followed, so the form that showed this can close. */
  navigate: []
}>()

const { t } = useI18n()
</script>

<template>
  <Alert kind="warning" class="flex flex-col items-start gap-1">
    <p>{{ t('activities.measured.sameEffort') }}</p>
    <RouterLink
      :to="{ name: 'activity', params: { id: activityId } }"
      class="font-medium underline underline-offset-2"
      @click="emit('navigate')"
    >
      {{ t('activities.measured.sameEffortLink') }}
    </RouterLink>
  </Alert>
</template>
