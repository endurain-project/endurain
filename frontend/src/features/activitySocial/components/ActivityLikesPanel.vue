<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'
import { LoaderCircle } from '@lucide/vue'

import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import UserAvatar from '@/components/UserAvatar.vue'
import { useLikesQuery } from '@/features/activitySocial/composables/useActivitySocial'

/**
 * The people who liked an activity, newest first. Loads while mounted. A slice can be short or
 * empty while more remain, so "Load more" shows for as long as there is a next page.
 */
const props = defineProps<{
  /** The activity whose likers are listed. */
  activityId: string
}>()

const { t } = useI18n()
const likes = useLikesQuery(() => props.activityId)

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
  <div class="flex flex-col gap-3">
    <div v-if="likes.isPending.value" class="flex flex-col gap-2" aria-busy="true">
      <Skeleton v-for="n in 3" :key="n" class="h-10 w-full rounded-input" />
    </div>

    <div v-else-if="likes.isError.value" class="flex flex-col items-start gap-2">
      <p class="text-hint" role="alert">{{ t('activities.social.likes.loadError') }}</p>
      <Button type="button" variant="outline" size="sm" @click="() => likes.refetch()">
        {{ t('activities.error.retry') }}
      </Button>
    </div>

    <p v-else-if="isEmpty" class="text-body">{{ t('activities.social.likes.empty') }}</p>

    <ul v-if="likers.length > 0" class="flex flex-col gap-2">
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
      {{ t('activities.social.likes.loadMore') }}
    </Button>
  </div>
</template>
