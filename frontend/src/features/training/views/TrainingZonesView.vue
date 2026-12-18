<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import type { EffectiveZones, TrainingSport, ZoneKind, ZoneSet } from '@/features/training/types'

import ZoneKindCard from '@/features/training/components/ZoneKindCard.vue'
import ZoneSetFormDialog from '@/features/training/components/ZoneSetFormDialog.vue'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { ErrorState } from '@/components/ui/error-state'
import { Skeleton } from '@/components/ui/skeleton'
import { useToasts } from '@/composables/useToasts'
import { isStaleWrite } from '@/services/ifMatch'
import { useCurrentUser } from '@/features/auth/composables/useCurrentUser'
import { ZONE_KINDS } from '@/features/training/constants'
import {
  useDeleteZoneSetMutation,
  useZoneSetsQuery,
} from '@/features/training/composables/useZones'

const { t } = useI18n()
const toasts = useToasts()

const { data: currentUser } = useCurrentUser()
const units = computed(() => currentUser.value?.units ?? 'metric')

const zoneSetsQuery = useZoneSetsQuery()
const deleteZoneSetMutation = useDeleteZoneSetMutation()

/** What the zone form was opened for. */
interface ZoneTarget {
  kind: ZoneKind
  sport: TrainingSport | null
  zoneSet: ZoneSet | null
  current: EffectiveZones | null
}

const isZoneFormOpen = ref(false)
const zoneTarget = ref<ZoneTarget>({
  kind: 'heart_rate',
  sport: null,
  zoneSet: null,
  current: null,
})

/** Opens the zone form for the kind and sport a card has selected. */
function openZoneForm(target: ZoneTarget): void {
  zoneTarget.value = target
  isZoneFormOpen.value = true
}

// Reset confirmation state.
const isResetOpen = ref(false)
const zoneSetToReset = ref<ZoneSet | null>(null)

/** Opens the reset confirmation for the given zone set. */
function openReset(zoneSet: ZoneSet): void {
  zoneSetToReset.value = zoneSet
  isResetOpen.value = true
}

/**
 * What replaces the zone set being reset: for one sport, the set for all sports or the default
 * zones; for all sports, the default zones of each sport without a set of its own.
 */
const resetBody = computed(() => {
  const sport = zoneSetToReset.value?.sport
  return sport
    ? t('training.zones.reset.bodySport', { sport: t(`training.sports.${sport}`) })
    : t('training.zones.reset.bodyAll')
})

/**
 * Deletes the pending zone set, so the set for all sports or the default zones apply in its place,
 * and reports the outcome.
 */
function confirmReset(): void {
  const zoneSet = zoneSetToReset.value
  if (!zoneSet) {
    return
  }
  deleteZoneSetMutation.mutate(
    { id: zoneSet.id, version: zoneSet.version },
    {
      onSuccess: () => {
        isResetOpen.value = false
        toasts.success(t('training.zones.reset.success'))
      },
      onError: (error) => {
        if (isStaleWrite(error)) {
          isResetOpen.value = false
        }
        toasts.error(isStaleWrite(error) ? t('app.staleError') : t('training.zones.reset.error'))
      },
    },
  )
}
</script>

<template>
  <div class="flex flex-col gap-3">
    <div class="flex flex-col gap-1">
      <h1 class="text-page-title">{{ t('training.zones.title') }}</h1>
      <p class="text-body">{{ t('training.zones.subtitle') }}</p>
    </div>

    <Card v-if="zoneSetsQuery.isError.value">
      <ErrorState
        :title="t('training.zones.error.title')"
        :description="t('training.zones.error.description')"
        @retry="zoneSetsQuery.refetch()"
      >
        <template #action="{ retry: onRetry }">
          <Button variant="outline" @click="onRetry">
            {{ t('training.zones.error.retry') }}
          </Button>
        </template>
      </ErrorState>
    </Card>

    <div
      v-else-if="zoneSetsQuery.isPending.value"
      class="grid grid-cols-1 gap-3 xl:grid-cols-3"
      aria-busy="true"
    >
      <Skeleton v-for="kind in ZONE_KINDS" :key="kind" class="h-72 rounded-card" />
    </div>

    <div v-else class="grid grid-cols-1 gap-3 xl:grid-cols-3">
      <ZoneKindCard
        v-for="kind in ZONE_KINDS"
        :key="kind"
        :kind="kind"
        :zone-sets="zoneSetsQuery.data.value ?? []"
        :units="units"
        @edit="openZoneForm"
        @reset="openReset"
      />
    </div>

    <ZoneSetFormDialog
      v-model:open="isZoneFormOpen"
      :kind="zoneTarget.kind"
      :sport="zoneTarget.sport"
      :zone-set="zoneTarget.zoneSet"
      :current="zoneTarget.current"
      :units="units"
      @success="(message) => toasts.success(message)"
      @error="(message) => toasts.error(message)"
    />

    <ConfirmDialog
      v-model:open="isResetOpen"
      :title="t('training.zones.reset.title')"
      :description="resetBody"
      :confirm-label="t('training.zones.reset.confirm')"
      :cancel-label="t('training.zones.reset.cancel')"
      :close-label="t('training.zones.reset.close')"
      :pending="deleteZoneSetMutation.isPending.value"
      @confirm="confirmReset"
    />
  </div>
</template>
