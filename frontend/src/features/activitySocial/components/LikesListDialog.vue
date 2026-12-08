<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'
import { LoaderCircle } from '@lucide/vue'

import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Skeleton } from '@/components/ui/skeleton'
import UserAvatar from '@/components/UserAvatar.vue'
import { useLikesQuery } from '@/features/activitySocial/composables/useActivitySocial'

/**
 * The people who liked an activity, newest first. Loads only while open. A slice can be
 * short or empty while more remain, so "Load more" shows for as long as there is a next page.
 */
const open = defineModel<boolean>('open', { required: true })

const props = defineProps<{
  /** The activity whose likers are listed. */
  activityId: string
}>()

const { t } = useI18n()
const likes = useLikesQuery(() => props.activityId, open)

const likers = computed(() =>
  (likes.data.value?.pages ?? []).flatMap((slice) =>
    slice.items.map((item) => ({ id: item.id, user: slice.users.get(item.userId) ?? null })),
  ),
)
const isEmpty = computed(
  () =>
    !likes.isPending.value &&
    !likes.isError.value &&
    likers.value.length === 0 &&
    !likes.hasNextPage.value,
)
</script>

<template>
  <Dialog v-model:open="open">
    <DialogContent :close-label="t('activities.social.likesDialog.close')">
      <DialogHeader>
        <DialogTitle>{{ t('activities.social.likesDialog.title') }}</DialogTitle>
        <DialogDescription>{{ t('activities.social.likesDialog.description') }}</DialogDescription>
      </DialogHeader>

      <div v-if="likes.isPending.value" class="flex flex-col gap-2" aria-busy="true">
        <Skeleton v-for="n in 3" :key="n" class="h-10 w-full rounded-input" />
      </div>

      <div v-else-if="likes.isError.value" class="flex flex-col items-start gap-2">
        <p class="text-hint" role="alert">{{ t('activities.social.likesDialog.loadError') }}</p>
        <Button type="button" variant="outline" size="sm" @click="() => likes.refetch()">
          {{ t('activities.error.retry') }}
        </Button>
      </div>

      <p v-else-if="isEmpty" class="text-body">{{ t('activities.social.likesDialog.empty') }}</p>

      <ul v-if="likers.length > 0" class="flex max-h-80 flex-col gap-2 overflow-y-auto">
        <li v-for="liker in likers" :key="liker.id" class="flex items-center gap-3">
          <UserAvatar
            :src="liker.user?.avatarUrl"
            :alt="liker.user?.name ?? ''"
            size-class="size-8"
            icon-class="size-5"
          />
          <p class="min-w-0 truncate text-item-title">
            <RouterLink
              v-if="liker.user"
              :to="{ name: 'user', params: { id: liker.user.id } }"
              class="hover:underline"
            >
              <bdi>{{ liker.user.name }}</bdi>
            </RouterLink>
            <span v-else>{{ t('activities.social.unknownUser') }}</span>
          </p>
        </li>
      </ul>

      <Button
        v-if="likes.hasNextPage.value"
        type="button"
        variant="outline"
        size="sm"
        class="self-center"
        :disabled="likes.isFetchingNextPage.value"
        @click="() => likes.fetchNextPage()"
      >
        <LoaderCircle
          v-if="likes.isFetchingNextPage.value"
          class="size-4 animate-spin"
          aria-hidden="true"
        />
        {{ t('activities.social.likesDialog.loadMore') }}
      </Button>
    </DialogContent>
  </Dialog>
</template>
