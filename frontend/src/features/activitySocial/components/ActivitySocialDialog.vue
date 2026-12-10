<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import type { ActivityOwner } from '@/features/activities/types'

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import UserAvatar from '@/components/UserAvatar.vue'
import ActivityCommentsPanel from '@/features/activitySocial/components/ActivityCommentsPanel.vue'
import ActivityLikesPanel from '@/features/activitySocial/components/ActivityLikesPanel.vue'

/** The tab a viewer reads in the dialog. */
export type SocialTab = 'likes' | 'comments'

/**
 * The likes and comments of an activity in one dialog, headed by the activity's name and, when
 * known, its owner's avatar. The likes tab shows only when the viewer may list the likers.
 */
const open = defineModel<boolean>('open', { required: true })
/** The selected tab; the opener sets it to the tab of the count the viewer clicked. */
const tab = defineModel<SocialTab>('tab', { required: true })

defineProps<{
  /** The activity whose likes and comments are shown. */
  activityId: string
  /** The activity's name, shown as the title. */
  activityName: string
  /** The activity's owner, or `null` when the caller does not know them. */
  owner: ActivityOwner | null
  /** Whether the viewer may list the likers. */
  showLikes: boolean
  /** The activity's like count. */
  likeCount: number
  /** The activity's comment count. */
  commentCount: number
}>()

const { t } = useI18n()

/**
 * A full-screen sheet below `sm` and a centered dialog from `sm` up, laid out as a column so the
 * active tab's content scrolls under a fixed header and tab list.
 */
const contentClass =
  'inset-0 top-0 left-0 flex h-dvh max-w-none translate-x-0 translate-y-0 flex-col gap-3 rounded-none border-0 sm:inset-auto sm:top-1/2 sm:left-1/2 sm:h-auto sm:max-h-[85dvh] sm:max-w-lg sm:-translate-x-1/2 sm:-translate-y-1/2 sm:rounded-card sm:border'

/** Narrows the tabs' plain string model to a {@link SocialTab}. */
function onTabChange(value: string | number): void {
  tab.value = value === 'likes' ? 'likes' : 'comments'
}
</script>

<template>
  <Dialog v-model:open="open">
    <DialogContent :class="contentClass" :close-label="t('activities.social.dialog.close')">
      <DialogHeader class="shrink-0">
        <div class="flex min-w-0 items-center gap-3">
          <UserAvatar
            v-if="owner"
            :src="owner.avatarUrl"
            :alt="owner.name"
            size-class="size-8"
            icon-class="size-5"
          />
          <DialogTitle class="min-w-0 truncate">{{ activityName }}</DialogTitle>
        </div>
        <DialogDescription>{{ t('activities.social.dialog.description') }}</DialogDescription>
      </DialogHeader>

      <Tabs
        :model-value="tab"
        class="flex min-h-0 flex-1 flex-col"
        @update:model-value="onTabChange"
      >
        <TabsList class="flex w-full shrink-0">
          <TabsTrigger v-if="showLikes" value="likes" class="min-w-0 flex-1">
            <span class="truncate">{{
              t('activities.social.dialog.likesTab', { count: likeCount })
            }}</span>
          </TabsTrigger>
          <TabsTrigger value="comments" class="min-w-0 flex-1">
            <span class="truncate">{{
              t('activities.social.dialog.commentsTab', { count: commentCount })
            }}</span>
          </TabsTrigger>
        </TabsList>
        <TabsContent
          v-if="showLikes"
          value="likes"
          data-testid="likes-scroll"
          class="min-h-0 flex-1 overflow-y-auto"
        >
          <ActivityLikesPanel :activity-id="activityId" />
        </TabsContent>
        <TabsContent value="comments" class="flex min-h-0 flex-1 flex-col">
          <ActivityCommentsPanel :key="activityId" :activity-id="activityId" pinned />
        </TabsContent>
      </Tabs>
    </DialogContent>
  </Dialog>
</template>
