<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'
import { MessageCircle, ThumbsUp } from '@lucide/vue'

import type { ActivitySummary } from '@/features/activities/types'

import { Button } from '@/components/ui/button'
import { useToasts } from '@/composables/useToasts'
import { isActivityOwner } from '@/features/activities/utils/privacy'
import LikesListDialog from '@/features/activitySocial/components/LikesListDialog.vue'
import {
  isLikeConflict,
  useToggleLikeMutation,
} from '@/features/activitySocial/composables/useActivitySocial'
import { cn } from '@/lib/utils'

/**
 * The likes and comment summary of an activity: the viewer's like toggle, the like count (which
 * opens the likers when the viewer may list them) and a comment count linking to the comments.
 * Renders nothing when the viewer gets no social data.
 */
const props = defineProps<{
  /** The activity whose social summary is shown. */
  activity: ActivitySummary
  /** The viewer's user id, or `null` when unauthenticated. */
  currentUserId: string | null
}>()

const { t } = useI18n()
const toasts = useToasts()
const toggleLike = useToggleLikeMutation()

const social = computed(() => props.activity.social)
const canLike = computed(() => !isActivityOwner(props.activity, props.currentUserId))
const hasLiked = computed(() => social.value?.viewerLikeId != null)
const isLikersOpen = ref(false)

const commentsRoute = computed(() => ({
  name: 'activity',
  params: { id: props.activity.id },
  hash: '#comments',
}))

/** Adds a like, or removes the viewer's; a like that already exists refreshes silently. */
function onToggleLike(): void {
  if (!social.value) {
    return
  }
  toggleLike.mutate(
    { activityId: props.activity.id, likeId: social.value.viewerLikeId },
    {
      onError: (error) => {
        if (!isLikeConflict(error)) {
          toasts.error(t('activities.social.likeError'))
        }
      },
    },
  )
}
</script>

<template>
  <div
    v-if="social"
    data-testid="activity-social-bar"
    class="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-border pt-2"
  >
    <div v-if="canLike || social.likeCount > 0" class="inline-flex items-center">
      <Button
        v-if="canLike"
        type="button"
        variant="ghost"
        size="icon-sm"
        :class="cn(hasLiked && 'text-primary')"
        :aria-pressed="hasLiked"
        :aria-label="t('activities.social.like')"
        :title="t('activities.social.like')"
        :disabled="toggleLike.isPending.value"
        @click="onToggleLike"
      >
        <ThumbsUp class="size-4" :fill="hasLiked ? 'currentColor' : 'none'" aria-hidden="true" />
      </Button>

      <template v-if="social.likeCount > 0">
        <button
          v-if="social.isLikeListVisible"
          type="button"
          class="rounded-input text-caption hover:underline focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
          @click="isLikersOpen = true"
        >
          {{ t('activities.social.likeCount', { count: social.likeCount }) }}
        </button>
        <span v-else class="text-caption">
          {{ t('activities.social.likeCount', { count: social.likeCount }) }}
        </span>
      </template>
    </div>

    <RouterLink
      :to="commentsRoute"
      class="inline-flex items-center gap-1.5 rounded-input text-caption hover:underline focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
    >
      <MessageCircle class="size-4" aria-hidden="true" />
      {{ t('activities.social.commentCount', { count: social.commentCount }) }}
    </RouterLink>

    <LikesListDialog
      v-if="social.isLikeListVisible"
      v-model:open="isLikersOpen"
      :activity-id="activity.id"
    />
  </div>
</template>
