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
import { useKudosQuery } from '@/features/activitySocial/composables/useActivitySocial'

/**
 * The people who gave kudos to an activity, newest first. Loads only while open. A slice can be
 * short or empty while more remain, so "Load more" shows for as long as there is a next page.
 */
const open = defineModel<boolean>('open', { required: true })

const props = defineProps<{
  /** The activity whose givers are listed. */
  activityId: string
}>()

const { t } = useI18n()
const kudos = useKudosQuery(() => props.activityId, open)

const givers = computed(() =>
  (kudos.data.value?.pages ?? []).flatMap((slice) =>
    slice.items.map((item) => ({ id: item.id, user: slice.users.get(item.userId) ?? null })),
  ),
)
const isEmpty = computed(
  () =>
    !kudos.isPending.value &&
    !kudos.isError.value &&
    givers.value.length === 0 &&
    !kudos.hasNextPage.value,
)
</script>

<template>
  <Dialog v-model:open="open">
    <DialogContent :close-label="t('activities.social.kudosDialog.close')">
      <DialogHeader>
        <DialogTitle>{{ t('activities.social.kudosDialog.title') }}</DialogTitle>
        <DialogDescription>{{ t('activities.social.kudosDialog.description') }}</DialogDescription>
      </DialogHeader>

      <div v-if="kudos.isPending.value" class="flex flex-col gap-2" aria-busy="true">
        <Skeleton v-for="n in 3" :key="n" class="h-10 w-full rounded-input" />
      </div>

      <div v-else-if="kudos.isError.value" class="flex flex-col items-start gap-2">
        <p class="text-hint" role="alert">{{ t('activities.social.kudosDialog.loadError') }}</p>
        <Button type="button" variant="outline" size="sm" @click="() => kudos.refetch()">
          {{ t('activities.error.retry') }}
        </Button>
      </div>

      <p v-else-if="isEmpty" class="text-body">{{ t('activities.social.kudosDialog.empty') }}</p>

      <ul v-if="givers.length > 0" class="flex max-h-80 flex-col gap-2 overflow-y-auto">
        <li v-for="giver in givers" :key="giver.id" class="flex items-center gap-3">
          <UserAvatar
            :src="giver.user?.avatarUrl"
            :alt="giver.user?.name ?? ''"
            size-class="size-8"
            icon-class="size-5"
          />
          <p class="min-w-0 truncate text-item-title">
            <RouterLink
              v-if="giver.user"
              :to="{ name: 'user', params: { id: giver.user.id } }"
              class="hover:underline"
            >
              <bdi>{{ giver.user.name }}</bdi>
            </RouterLink>
            <span v-else>{{ t('activities.social.unknownUser') }}</span>
          </p>
        </li>
      </ul>

      <Button
        v-if="kudos.hasNextPage.value"
        type="button"
        variant="outline"
        size="sm"
        class="self-center"
        :disabled="kudos.isFetchingNextPage.value"
        @click="() => kudos.fetchNextPage()"
      >
        <LoaderCircle
          v-if="kudos.isFetchingNextPage.value"
          class="size-4 animate-spin"
          aria-hidden="true"
        />
        {{ t('activities.social.kudosDialog.loadMore') }}
      </Button>
    </DialogContent>
  </Dialog>
</template>
