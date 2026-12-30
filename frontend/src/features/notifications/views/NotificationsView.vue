<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { BellOff, CheckCheck } from '@lucide/vue'

import LoadMoreButton from '@/components/LoadMoreButton.vue'
import NotificationItem from '@/features/notifications/components/NotificationItem.vue'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { ListPanel } from '@/components/ui/list-panel'
import { PageHeader } from '@/components/ui/page-header'
import { Skeleton } from '@/components/ui/skeleton'
import { useCurrentUser } from '@/features/auth/composables/useCurrentUser'
import { useToasts } from '@/composables/useToasts'
import { useInfiniteScroll } from '@/composables/useInfiniteScroll'
import {
  useInfiniteNotificationsQuery,
  useDeleteNotificationMutation,
  useMarkAllNotificationsReadMutation,
  useMarkNotificationReadMutation,
} from '@/features/notifications/composables/useNotifications'

const { t } = useI18n()
const { data: currentUser } = useCurrentUser()

const { data, isPending, isError, refetch, fetchNextPage, hasNextPage, isFetchingNextPage } =
  useInfiniteNotificationsQuery()
const markReadMutation = useMarkNotificationReadMutation()
const markAllReadMutation = useMarkAllNotificationsReadMutation()
const deleteMutation = useDeleteNotificationMutation()
const toasts = useToasts()

/** All loaded slices flattened into a single list for rendering. */
const notifications = computed(() => data.value?.pages.flatMap((slice) => slice.items) ?? [])
const isEmpty = computed(
  () => !isPending.value && !isError.value && notifications.value.length === 0,
)

/** Whether any loaded notification is still unread. */
const hasUnread = computed(() => notifications.value.some((item) => !item.read))

// Sentinel for infinite scroll; only mounted while another slice is available,
// so the observer tears down once the list is fully loaded.
const sentinel = ref<HTMLElement | null>(null)
useInfiniteScroll(sentinel, () => void fetchNextPage(), {
  enabled: () => hasNextPage.value && !isFetchingNextPage.value,
})

/** Refetches the list after an error. */
function refetchList(): void {
  void refetch()
}

/** Optimistically marks a notification read through the shared mutation. */
function onMarkRead(id: string): void {
  markReadMutation.mutate(id)
}

/** Deletes one notification; a failure rolls the row back and shows an error toast. */
function onDismiss(id: string): void {
  deleteMutation.mutate(id, { onError: () => toasts.error(t('notifications.dismissError')) })
}

/** Optimistically marks every notification read through the bulk mutation. */
function onMarkAllRead(): void {
  markAllReadMutation.mutate()
}
</script>

<template>
  <section class="flex flex-col gap-3">
    <PageHeader :title="t('notifications.title')" :description="t('notifications.subtitle')">
      <template v-if="hasUnread" #actions>
        <Button
          variant="outline"
          :disabled="markAllReadMutation.isPending.value"
          @click="onMarkAllRead"
        >
          <CheckCheck class="size-4" aria-hidden="true" />
          {{ t('notifications.markAllRead') }}
        </Button>
      </template>
    </PageHeader>

    <ListPanel
      :is-loading="isPending"
      :is-error="isError"
      :is-empty="isEmpty"
      :error-title="t('notifications.error.title')"
      :error-description="t('notifications.error.description')"
      :retry-label="t('notifications.error.retry')"
      @retry="refetchList"
    >
      <!-- Skeleton rows mirroring the item layout. -->
      <template #loading>
        <div class="divide-y divide-border" aria-busy="true">
          <div v-for="n in 6" :key="n" class="flex items-start gap-3 px-4 py-3">
            <Skeleton class="size-5 shrink-0 rounded-full" />
            <div class="flex-1 space-y-2">
              <Skeleton class="h-4 w-1/3" />
              <Skeleton class="h-3 w-2/3" />
            </div>
          </div>
        </div>
      </template>

      <template #empty>
        <EmptyState
          :title="t('notifications.empty.title')"
          :description="t('notifications.empty.description')"
        >
          <template #icon>
            <BellOff class="size-8" aria-hidden="true" />
          </template>
        </EmptyState>
      </template>

      <ul class="divide-y divide-border">
        <li v-for="item in notifications" :key="item.id">
          <NotificationItem
            :notification="item"
            :current-user-id="currentUser?.id"
            @mark-read="onMarkRead"
            @dismiss="onDismiss"
          />
        </li>
      </ul>
    </ListPanel>

    <!-- Infinite-scroll sentinel + accessible manual fallback. -->
    <div v-if="!isPending && !isError && hasNextPage" ref="sentinel" class="flex justify-center">
      <LoadMoreButton :pending="isFetchingNextPage" @load="fetchNextPage()" />
    </div>
  </section>
</template>
