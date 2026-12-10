<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'
import { MessageCircle, ThumbsUp } from '@lucide/vue'

import type { ActivityOwner, ActivitySummary } from '@/features/activities/types'

import { Button } from '@/components/ui/button'
import UserAvatar from '@/components/UserAvatar.vue'
import { useToasts } from '@/composables/useToasts'
import { isActivityOwner } from '@/features/activities/utils/privacy'
import ActivitySocialDialog, {
  type SocialTab,
} from '@/features/activitySocial/components/ActivitySocialDialog.vue'
import {
  isLikeConflict,
  useToggleLikeMutation,
} from '@/features/activitySocial/composables/useActivitySocial'
import { cn } from '@/lib/utils'

/**
 * The likes and comment summary of an activity: the viewer's like toggle, the like count (which
 * opens the likes when the viewer may list them, beside the faces of the latest likers) and the
 * comment count, which opens the comments, or links to them when the page shows them inline.
 * Renders nothing when the viewer gets no social data.
 */
const props = defineProps<{
  /** The activity whose social summary is shown. */
  activity: ActivitySummary
  /** The viewer's user id, or `null` when unauthenticated. */
  currentUserId: string | null
  /** The activity's owner for the dialog header, when the caller already has them. */
  owner?: ActivityOwner | null
  /** Whether the page holds the comments inline: the comment count then links to them. */
  commentsInline?: boolean
}>()

/** The look of the comment count, whether it links to the inline comments or opens the dialog. */
const countLinkClass =
  'inline-flex items-center gap-1.5 rounded-input text-caption hover:underline focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none'

/** The most faces shown beside the like count. */
const MAX_FACES = 3

const { t } = useI18n()
const toasts = useToasts()
const toggleLike = useToggleLikeMutation()

const social = computed(() => props.activity.social)
const canLike = computed(() => !isActivityOwner(props.activity, props.currentUserId))
const hasLiked = computed(() => social.value?.viewerLikeId != null)
const isDialogOpen = ref(false)
const dialogTab = ref<SocialTab>('comments')
/** The faces next to the like count: at most three. */
const faces = computed(() => social.value?.recentLikers.slice(0, MAX_FACES) ?? [])

/** Opens the dialog on the tab of the count the viewer clicked. */
function openDialog(tab: SocialTab): void {
  dialogTab.value = tab
  isDialogOpen.value = true
}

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
          class="inline-flex items-center gap-2 rounded-input text-caption hover:underline focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
          @click="openDialog('likes')"
        >
          <span
            v-if="faces.length > 0"
            data-testid="liker-facepile"
            class="flex -space-x-2"
            aria-hidden="true"
          >
            <span
              v-for="face in faces"
              :key="face.id"
              data-testid="liker-face"
              class="flex size-6 items-center justify-center overflow-hidden rounded-full bg-muted ring-2 ring-card"
            >
              <UserAvatar :src="face.avatarUrl" size-class="size-6" icon-class="size-4" />
            </span>
          </span>
          {{ t('activities.social.likeCount', { count: social.likeCount }) }}
        </button>
        <span v-else class="text-caption">
          {{ t('activities.social.likeCount', { count: social.likeCount }) }}
        </span>
      </template>
    </div>

    <RouterLink v-if="commentsInline" :to="commentsRoute" :class="countLinkClass">
      <MessageCircle class="size-4" aria-hidden="true" />
      {{ t('activities.social.commentCount', { count: social.commentCount }) }}
    </RouterLink>
    <button v-else type="button" :class="countLinkClass" @click="openDialog('comments')">
      <MessageCircle class="size-4" aria-hidden="true" />
      {{ t('activities.social.commentCount', { count: social.commentCount }) }}
    </button>

    <ActivitySocialDialog
      v-model:open="isDialogOpen"
      v-model:tab="dialogTab"
      :activity-id="activity.id"
      :activity-name="activity.name"
      :owner="owner ?? null"
      :show-likes="social.isLikeListVisible"
      :like-count="social.likeCount"
      :comment-count="social.commentCount"
    />
  </div>
</template>
