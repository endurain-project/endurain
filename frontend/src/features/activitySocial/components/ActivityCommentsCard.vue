<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import { Card } from '@/components/ui/card'
import ActivityCommentsPanel from '@/features/activitySocial/components/ActivityCommentsPanel.vue'

/** The comments of an activity inline on its page, under the `#comments` anchor. */
defineProps<{
  /** The activity commented on. */
  activityId: string
  /** The comment count from the activity's social summary. */
  commentCount: number
}>()

const { t } = useI18n()
</script>

<template>
  <Card id="comments" class="flex flex-col gap-3">
    <h2 class="text-card-heading">
      {{ t('activities.social.comments.title') }}
      <span class="text-hint">{{ commentCount }}</span>
    </h2>
    <ActivityCommentsPanel :key="activityId" :activity-id="activityId" />
  </Card>
</template>
