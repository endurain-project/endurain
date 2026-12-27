<script setup lang="ts">
import { computed, ref, useId } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'
import { Trophy } from '@lucide/vue'

import type { RecordSport, RecordType } from '@/features/activities/types'
import type { Units } from '@/features/activities/utils/format'

import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { EmptyState } from '@/components/ui/empty-state'
import { ErrorState } from '@/components/ui/error-state'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import BestEffortHistory from '@/features/activities/components/BestEffortHistory.vue'
import RecordEffortValue from '@/features/activities/components/RecordEffortValue.vue'
import { useUserRecordsQuery } from '@/features/activities/composables/useBestEfforts'
import {
  formatEffortDate,
  RECORD_SPORTS,
  recordLabelKey,
} from '@/features/activities/utils/records'

const props = defineProps<{
  /** The user whose records they are. */
  userId: string
  /** Whether they are the viewer's own. */
  own: boolean
  units: Units
}>()

const { t, locale } = useI18n()
const historyId = useId()

const sport = ref<RecordSport>('run')
/** The record whose history is open; one at a time. */
const openRecord = ref<RecordType | null>(null)

/** The switch's model: the tabs hand back a string, kept only when it names a sport. */
const sportModel = computed<string>({
  get: () => sport.value,
  set: (value) => {
    const match = RECORD_SPORTS.find((candidate) => candidate === value)
    if (match) {
      sport.value = match
      openRecord.value = null
    }
  },
})

const query = useUserRecordsQuery(() => props.userId, sport)
const records = computed(() => query.data.value ?? [])
const isEmpty = computed(() => records.value.every((record) => record.efforts.length === 0))

/** Shows a record's history, or hides it when it is shown. */
function toggle(recordType: RecordType): void {
  openRecord.value = openRecord.value === recordType ? null : recordType
}
</script>

<template>
  <Tabs v-model="sportModel" class="flex flex-col">
    <TabsList class="self-start" :aria-label="t('activities.records.sportLabel')">
      <TabsTrigger v-for="option in RECORD_SPORTS" :key="option" :value="option">
        {{ t(`home.sports.${option}`) }}
      </TabsTrigger>
    </TabsList>

    <TabsContent :value="sport">
      <Card>
        <div v-if="query.isPending.value" class="flex flex-col gap-3" aria-busy="true">
          <Skeleton v-for="n in 4" :key="n" class="h-12 w-full" />
        </div>

        <ErrorState
          v-else-if="query.isError.value"
          :title="t('activities.records.error')"
          class="py-4"
        >
          <template #action>
            <Button variant="outline" size="sm" @click="query.refetch()">
              {{ t('activities.error.retry') }}
            </Button>
          </template>
        </ErrorState>

        <EmptyState
          v-else-if="isEmpty"
          :title="
            own ? t('activities.records.empty.ownTitle') : t('activities.records.empty.otherTitle')
          "
          :description="own ? t('activities.records.empty.ownDescription') : undefined"
        >
          <template #icon>
            <Trophy class="size-8" aria-hidden="true" />
          </template>
        </EmptyState>

        <ul v-else class="divide-y divide-border">
          <li
            v-for="record in records"
            :key="record.recordType"
            class="flex flex-col gap-2 py-3 first:pt-0 last:pb-0"
            :data-testid="`record-${record.recordType}`"
          >
            <div class="flex items-center justify-between gap-3">
              <h3 class="text-item-title">{{ t(recordLabelKey(record.recordType)) }}</h3>
              <Button
                v-if="record.efforts.length > 0"
                variant="ghost"
                size="sm"
                :aria-expanded="openRecord === record.recordType"
                :aria-controls="
                  openRecord === record.recordType ? `${historyId}-${record.recordType}` : undefined
                "
                @click="toggle(record.recordType)"
              >
                {{ t('activities.records.history') }}
                <span class="sr-only">{{ t(recordLabelKey(record.recordType)) }}</span>
              </Button>
            </div>

            <p v-if="record.efforts.length === 0" class="text-meta text-muted-foreground">--</p>
            <ol v-else class="flex flex-col gap-1 text-meta">
              <li
                v-for="(effort, index) in record.efforts"
                :key="effort.activityId"
                class="flex items-baseline gap-3"
              >
                <span class="w-4 shrink-0 text-muted-foreground" aria-hidden="true">
                  {{ index + 1 }}
                </span>
                <RouterLink
                  :to="{ name: 'activity', params: { id: effort.activityId } }"
                  class="flex flex-1 flex-wrap items-baseline justify-between gap-x-3 hover:underline"
                >
                  <RecordEffortValue :effort="effort" :units="units" />
                  <span
                    v-if="effort.activityStartAt !== null"
                    class="text-muted-foreground"
                    data-testid="record-date"
                  >
                    {{ formatEffortDate(effort, locale) }}
                  </span>
                </RouterLink>
              </li>
            </ol>

            <BestEffortHistory
              v-if="openRecord === record.recordType"
              :id="`${historyId}-${record.recordType}`"
              :user-id="userId"
              :record-type="record.recordType"
              :units="units"
              class="border-t border-border pt-3"
            />
          </li>
        </ul>
      </Card>
    </TabsContent>
  </Tabs>
</template>
