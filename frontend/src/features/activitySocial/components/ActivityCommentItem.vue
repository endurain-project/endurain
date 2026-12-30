<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'
import { Trash2 } from '@lucide/vue'

import type { ActivityComment } from '@/features/activitySocial/types'
import type { PublicUser } from '@/features/users/types'

import { SafeHtml } from '@/components/federation'
import { Button } from '@/components/ui/button'
import UserAvatar from '@/components/UserAvatar.vue'
import { formatRelativeTime } from '@/utils/datetime'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'

/**
 * One comment of an activity: its author, when it was left and its plain-text body. The body is
 * isolated from the surrounding UI so right-to-left text and bidi marks cannot reorder it.
 */
const props = defineProps<{
  /** The comment to show. */
  comment: ActivityComment
  /** The comment's author, or `null` when the server left them out. */
  author: PublicUser | null
}>()

const emit = defineEmits<{
  /** The viewer asked to delete the comment. */
  delete: [comment: ActivityComment]
}>()

const { t, locale } = useI18n()
const { formatDateTime } = useDateTimeFormat()

const relativeTime = computed(() =>
  formatRelativeTime(props.comment.createdAt, new Date(), locale.value),
)
const absoluteTime = computed(() => formatDateTime(props.comment.createdAt))
</script>

<template>
  <li class="flex gap-3">
    <UserAvatar
      :src="author?.avatarUrl"
      :alt="author?.name ?? ''"
      size-class="size-8"
      icon-class="size-5"
      class="mt-0.5 shrink-0"
    />
    <div class="min-w-0 flex-1">
      <div class="flex items-center justify-between gap-2">
        <p class="flex min-w-0 items-baseline gap-2">
          <span class="min-w-0 truncate text-item-title">
            <RouterLink
              v-if="author"
              :to="{ name: 'user', params: { id: author.id } }"
              class="hover:underline"
            >
              <bdi>{{ author.name }}</bdi>
            </RouterLink>
            <span v-else>{{ t('activities.social.unknownUser') }}</span>
          </span>
          <time :datetime="comment.createdAt" :title="absoluteTime" class="shrink-0 text-caption">
            {{ relativeTime }}
          </time>
        </p>
        <Button
          v-if="comment.isDeletable"
          type="button"
          variant="ghostDestructive"
          size="icon-sm"
          :aria-label="t('activities.social.comments.delete')"
          :title="t('activities.social.comments.delete')"
          @click="emit('delete', comment)"
        >
          <Trash2 class="size-4" aria-hidden="true" />
        </Button>
      </div>
      <SafeHtml
        :source="comment.body"
        as="p"
        dir="auto"
        class="text-body wrap-anywhere whitespace-pre-line [unicode-bidi:isolate]"
      />
    </div>
  </li>
</template>
