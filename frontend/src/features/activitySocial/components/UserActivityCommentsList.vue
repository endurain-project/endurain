<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'
import { LoaderCircle, Trash2 } from '@lucide/vue'

import type { UserActivityComment } from '@/features/activitySocial/types'
import type { IdpStepUpResume } from '@/features/security/composables/useIdpStepUp'
import type { IdpReauth, StepUpInput } from '@/features/security/types'

import StepUpDialog from '@/features/security/components/StepUpDialog.vue'

import { SafeHtml } from '@/components/federation'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { useToasts } from '@/composables/useToasts'
import {
  useDeleteUserActivityCommentMutation,
  useUserActivityCommentsQuery,
} from '@/features/activitySocial/composables/useActivitySocial'
import {
  isStepUpFailed,
  isStepUpLocked,
  useIdpReauthChallenge,
} from '@/features/security/composables/useIdpStepUp'
import { useAdminStepUp, useResumeOnce } from '@/features/security/composables/useAdminStepUp'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'

/**
 * The Comments card on the user detail page: the activity comments the user wrote, newest first,
 * each with its date, a link to its activity and a delete action behind the administrator's step-up.
 * Bodies are plain text, isolated from the surrounding UI so bidi marks cannot reorder it.
 */
const props = defineProps<{
  /** The user whose comments to list. */
  userId: string
  /** The identity-provider sign-in the browser just returned from, if any. */
  resume: IdpStepUpResume | null
}>()

const { t } = useI18n()
const { formatDateTime } = useDateTimeFormat()
const toasts = useToasts()

const comments = useUserActivityCommentsQuery(() => props.userId)
const deleteComment = useDeleteUserActivityCommentMutation(() => props.userId)

const items = computed(() => comments.data.value?.pages.flatMap((slice) => slice.items) ?? [])
const isEmpty = computed(() => items.value.length === 0 && !comments.hasNextPage.value)

const commentToDelete = ref<UserActivityComment | null>(null)
const isDeleteOpen = ref(false)
const deleteReauth = ref<IdpReauth | null>(null)

const handleIdpChallenge = useIdpReauthChallenge()
const { requirePassword, requireMfa } = useAdminStepUp()

// Reopens the delete dialog once the identity-provider sign-in returns, as soon as the comment it was
// for is in the list.
useResumeOnce(
  () => props.resume,
  'admin_activity_comment_delete',
  (pending) =>
    pending.userId === props.userId &&
    typeof pending.commentId === 'string' &&
    items.value.some((comment) => comment.id === pending.commentId),
  (resume) => {
    commentToDelete.value =
      items.value.find((comment) => comment.id === resume.pending.commentId) ?? null
    deleteReauth.value = resume.reauth
    isDeleteOpen.value = true
  },
)

function askToDelete(comment: UserActivityComment): void {
  commentToDelete.value = comment
  isDeleteOpen.value = true
}

/** Deletes the chosen comment with the administrator's step-up; a refused step-up keeps the dialog open. */
function confirmDelete(stepUp: StepUpInput): void {
  const comment = commentToDelete.value
  if (!comment) {
    return
  }
  deleteComment.mutate(
    { comment, stepUp },
    {
      onSuccess: () => {
        isDeleteOpen.value = false
        toasts.success(t('settings.users.comments.deleted'))
      },
      onError: (error) => {
        if (handleIdpChallenge(error)) {
          return
        }
        if (isStepUpLocked(error)) {
          toasts.error(t('settings.security.stepUp.tooManyAttempts'))
        } else if (isStepUpFailed(error)) {
          toasts.error(t('settings.security.linked.invalidCredentials'))
        } else {
          isDeleteOpen.value = false
          toasts.error(t('settings.users.comments.deleteError'))
        }
      },
    },
  )
}
</script>

<template>
  <Card class="flex flex-col gap-3">
    <div class="flex flex-col gap-1">
      <h2 class="text-card-heading">{{ t('settings.users.comments.title') }}</h2>
      <p class="text-hint">{{ t('settings.users.comments.subtitle') }}</p>
    </div>

    <div v-if="comments.isPending.value" class="flex flex-col gap-2" aria-busy="true">
      <Skeleton v-for="n in 2" :key="n" class="h-14 w-full rounded-input" />
    </div>

    <div v-else-if="comments.isError.value" class="flex flex-col items-start gap-2">
      <p class="text-hint" role="alert">{{ t('settings.users.comments.error') }}</p>
      <Button type="button" variant="outline" size="sm" @click="() => comments.refetch()">
        {{ t('settings.users.comments.retry') }}
      </Button>
    </div>

    <p v-else-if="isEmpty" class="text-hint">{{ t('settings.users.comments.empty') }}</p>

    <template v-else>
      <ul
        v-if="items.length > 0"
        class="divide-y divide-border overflow-hidden rounded-card border border-border"
      >
        <li
          v-for="comment in items"
          :key="comment.id"
          class="flex items-start justify-between gap-3 px-4 py-3"
        >
          <div class="min-w-0 flex-1">
            <p class="flex flex-wrap items-baseline gap-x-2 text-caption">
              <time :datetime="comment.createdAt">
                {{ formatDateTime(comment.createdAt) }}
              </time>
              <RouterLink
                :to="{ name: 'activity', params: { id: comment.activityId }, hash: '#comments' }"
                class="hover:underline"
              >
                {{ t('settings.users.comments.viewActivity') }}
              </RouterLink>
            </p>
            <SafeHtml
              :source="comment.body"
              as="p"
              dir="auto"
              class="text-body wrap-anywhere whitespace-pre-line [unicode-bidi:isolate]"
            />
          </div>
          <Button
            type="button"
            variant="ghostDestructive"
            size="icon-sm"
            :aria-label="t('settings.users.comments.delete')"
            :title="t('settings.users.comments.delete')"
            @click="askToDelete(comment)"
          >
            <Trash2 class="size-4" aria-hidden="true" />
          </Button>
        </li>
      </ul>

      <Button
        v-if="comments.hasNextPage.value"
        type="button"
        variant="outline"
        size="sm"
        class="self-start"
        :disabled="comments.isFetchingNextPage.value"
        @click="() => comments.fetchNextPage()"
      >
        <LoaderCircle
          v-if="comments.isFetchingNextPage.value"
          class="size-4 animate-spin"
          aria-hidden="true"
        />
        {{ t('settings.users.comments.loadMore') }}
      </Button>
    </template>

    <StepUpDialog
      v-model:open="isDeleteOpen"
      v-model:reauth="deleteReauth"
      action="admin_activity_comment_delete"
      :title="t('settings.users.comments.deleteTitle')"
      :description="t('settings.users.comments.deleteBody')"
      :confirm-label="t('settings.users.comments.deleteConfirm')"
      :require-password="requirePassword"
      :require-mfa="requireMfa"
      :pending-context="{ userId, commentId: commentToDelete?.id }"
      destructive
      :pending="deleteComment.isPending.value"
      @confirm="confirmDelete"
    />
  </Card>
</template>
