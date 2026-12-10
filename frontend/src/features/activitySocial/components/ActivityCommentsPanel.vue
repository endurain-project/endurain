<script setup lang="ts">
import { computed, nextTick, ref, useTemplateRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { LoaderCircle } from '@lucide/vue'

import type { ActivityComment } from '@/features/activitySocial/types'

import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { FormField } from '@/components/ui/form-field'
import { inputFieldClass } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { useToasts } from '@/composables/useToasts'
import ActivityCommentItem from '@/features/activitySocial/components/ActivityCommentItem.vue'
import {
  useCommentsQuery,
  useDeleteCommentMutation,
  usePostCommentMutation,
} from '@/features/activitySocial/composables/useActivitySocial'
import { cn } from '@/lib/utils'
import { isProblem } from '@/services/problems'

/** The longest comment the server accepts, in characters. */
const COMMENT_MAX_LENGTH = 1000

/**
 * The comments on an activity, oldest first, with a composer and the delete flow. The server
 * decides who may delete which comment (`isDeletable`).
 */
const props = defineProps<{
  /** The activity commented on. */
  activityId: string
  /** Scrolls the thread inside the panel and keeps the composer below it, for a parent of fixed height. */
  pinned?: boolean
}>()

const { t } = useI18n()
const toasts = useToasts()

const comments = useCommentsQuery(() => props.activityId)
const postComment = usePostCommentMutation()
const deleteComment = useDeleteCommentMutation()

/** The comments oldest to newest: the slices and each slice's items arrive newest first. */
const thread = computed(() =>
  [...(comments.data.value?.pages ?? [])]
    .reverse()
    .flatMap((slice) =>
      [...slice.items]
        .reverse()
        .map((comment) => ({ comment, author: slice.users.get(comment.userId) ?? null })),
    ),
)
const isEmpty = computed(
  () =>
    !comments.isPending.value &&
    !comments.isError.value &&
    thread.value.length === 0 &&
    !comments.hasNextPage.value,
)

const composer = useTemplateRef<HTMLTextAreaElement>('composer')
const draft = ref('')
const postError = ref('')
const charactersLeft = computed(() => COMMENT_MAX_LENGTH - draft.value.length)
const canPost = computed(() => draft.value.trim() !== '' && !postComment.isPending.value)

// A new draft clears the previous failure message.
watch(draft, () => {
  postError.value = ''
})

/** Posts the draft. On success the draft clears; on failure it stays so nothing is lost. */
function onSubmit(): void {
  if (!canPost.value) {
    return
  }
  postComment.mutate(
    { activityId: props.activityId, body: draft.value },
    {
      onSuccess: () => {
        draft.value = ''
        toasts.success(t('activities.social.comments.posted'))
        void focusComposer()
      },
      onError: (error) => {
        // A conflict is the per-activity comment limit.
        const message = isProblem(error, 'conflict')
          ? t('activities.social.comments.limitReached')
          : t('activities.social.comments.postError')
        postError.value = message
        toasts.error(message)
      },
    },
  )
}

const commentToDelete = ref<ActivityComment | null>(null)
const isDeleteOpen = ref(false)

/** Puts keyboard focus back in the composer once the DOM has settled. */
async function focusComposer(): Promise<void> {
  await nextTick()
  composer.value?.focus()
}

function askToDelete(comment: ActivityComment): void {
  commentToDelete.value = comment
  isDeleteOpen.value = true
}

function confirmDelete(): void {
  const comment = commentToDelete.value
  if (!comment) {
    return
  }
  deleteComment.mutate(
    { activityId: props.activityId, commentId: comment.id },
    {
      onSuccess: () => {
        isDeleteOpen.value = false
        toasts.success(t('activities.social.comments.deleted'))
      },
      onError: () => {
        isDeleteOpen.value = false
        toasts.error(t('activities.social.comments.deleteError'))
      },
      // The trigger button is gone or the dialog closed either way: keep focus inside the panel.
      onSettled: () => focusComposer(),
    },
  )
}
</script>

<template>
  <div :class="cn('flex flex-col gap-3', pinned && 'min-h-0 flex-1')">
    <div
      data-testid="comments-thread"
      :class="cn('flex flex-col gap-3', pinned && 'min-h-0 flex-1 overflow-y-auto')"
    >
      <div v-if="comments.isPending.value" class="flex flex-col gap-3" aria-busy="true">
        <Skeleton v-for="n in 2" :key="n" class="h-12 w-full rounded-input" />
      </div>

      <div v-else-if="comments.isError.value" class="flex flex-col items-start gap-2">
        <p class="text-hint" role="alert">{{ t('activities.social.comments.loadError') }}</p>
        <Button type="button" variant="outline" size="sm" @click="() => comments.refetch()">
          {{ t('activities.error.retry') }}
        </Button>
      </div>

      <template v-else>
        <Button
          v-if="comments.hasNextPage.value"
          type="button"
          variant="ghost"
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
          {{ t('activities.social.comments.showOlder') }}
        </Button>

        <p v-if="isEmpty" class="text-body">{{ t('activities.social.comments.empty') }}</p>

        <ul v-if="thread.length > 0" class="flex flex-col gap-4">
          <ActivityCommentItem
            v-for="entry in thread"
            :key="entry.comment.id"
            :comment="entry.comment"
            :author="entry.author"
            @delete="askToDelete"
          />
        </ul>
      </template>
    </div>

    <form
      class="flex min-w-0 shrink-0 flex-col gap-2 border-t border-border pt-3"
      novalidate
      @submit.prevent="onSubmit"
    >
      <FormField :label="t('activities.social.comments.label')" :error="postError">
        <template #default="{ fieldId, describedBy }">
          <textarea
            :id="fieldId"
            ref="composer"
            v-model="draft"
            :class="inputFieldClass"
            :maxlength="COMMENT_MAX_LENGTH"
            :placeholder="t('activities.social.comments.placeholder')"
            :aria-describedby="describedBy"
            :aria-invalid="postError !== ''"
            rows="3"
            :readonly="postComment.isPending.value"
          />
        </template>
      </FormField>
      <div class="flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
        <p class="min-w-0 text-hint">
          {{ t('activities.social.comments.charactersLeft', { count: charactersLeft }) }}
        </p>
        <Button type="submit" size="sm" :disabled="!canPost">
          <LoaderCircle
            v-if="postComment.isPending.value"
            class="size-4 animate-spin"
            aria-hidden="true"
          />
          {{
            postComment.isPending.value
              ? t('activities.social.comments.posting')
              : t('activities.social.comments.post')
          }}
        </Button>
      </div>
    </form>

    <ConfirmDialog
      v-model:open="isDeleteOpen"
      :title="t('activities.social.comments.deleteTitle')"
      :description="t('activities.social.comments.deleteBody')"
      :confirm-label="t('activities.social.comments.deleteConfirm')"
      :cancel-label="t('activities.social.comments.cancel')"
      :close-label="t('activities.social.comments.close')"
      :pending="deleteComment.isPending.value"
      @confirm="confirmDelete"
    />
  </div>
</template>
