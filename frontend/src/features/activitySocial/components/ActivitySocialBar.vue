<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'
import { MessageCircle, ThumbsUp } from '@lucide/vue'

import type { ActivitySummary } from '@/features/activities/types'

import { Button } from '@/components/ui/button'
import { useToasts } from '@/composables/useToasts'
import { isActivityOwner } from '@/features/activities/utils/privacy'
import KudosListDialog from '@/features/activitySocial/components/KudosListDialog.vue'
import {
  isKudosConflict,
  useToggleKudosMutation,
} from '@/features/activitySocial/composables/useActivitySocial'
import { cn } from '@/lib/utils'

/**
 * The kudos and comment summary of an activity: the viewer's kudos toggle, the kudos count (which
 * opens the givers when the viewer may list them) and a comment count linking to the comments.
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
const toggleKudos = useToggleKudosMutation()

const social = computed(() => props.activity.social)
const canGiveKudos = computed(() => !isActivityOwner(props.activity, props.currentUserId))
const hasGivenKudos = computed(() => social.value?.viewerKudosId != null)
const isGiversOpen = ref(false)

const commentsRoute = computed(() => ({
  name: 'activity',
  params: { id: props.activity.id },
  hash: '#comments',
}))

/** Gives kudos, or takes the viewer's back; a kudos that already exists refreshes silently. */
function onToggleKudos(): void {
  if (!social.value) {
    return
  }
  toggleKudos.mutate(
    { activityId: props.activity.id, kudosId: social.value.viewerKudosId },
    {
      onError: (error) => {
        if (!isKudosConflict(error)) {
          toasts.error(t('activities.social.kudosError'))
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
    <div v-if="canGiveKudos || social.kudosCount > 0" class="inline-flex items-center">
      <Button
        v-if="canGiveKudos"
        type="button"
        variant="ghost"
        size="icon-sm"
        :class="cn(hasGivenKudos && 'text-primary')"
        :aria-pressed="hasGivenKudos"
        :aria-label="
          hasGivenKudos ? t('activities.social.takeBackKudos') : t('activities.social.giveKudos')
        "
        :title="
          hasGivenKudos ? t('activities.social.takeBackKudos') : t('activities.social.giveKudos')
        "
        :disabled="toggleKudos.isPending.value"
        @click="onToggleKudos"
      >
        <ThumbsUp
          class="size-4"
          :fill="hasGivenKudos ? 'currentColor' : 'none'"
          aria-hidden="true"
        />
      </Button>

      <template v-if="social.kudosCount > 0">
        <button
          v-if="social.isKudosListVisible"
          type="button"
          class="rounded-input text-caption hover:underline focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
          @click="isGiversOpen = true"
        >
          {{ t('activities.social.kudosCount', { count: social.kudosCount }) }}
        </button>
        <span v-else class="text-caption">
          {{ t('activities.social.kudosCount', { count: social.kudosCount }) }}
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

    <KudosListDialog
      v-if="social.isKudosListVisible"
      v-model:open="isGiversOpen"
      :activity-id="activity.id"
    />
  </div>
</template>
