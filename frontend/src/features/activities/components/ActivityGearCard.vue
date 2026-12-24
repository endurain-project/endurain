<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Pencil, Plus, Trash2 } from '@lucide/vue'

import type { Activity } from '@/features/activities/types'
import type { GearType } from '@/features/gears/types'

import ActivityGearFields from '@/features/activities/components/ActivityGearFields.vue'
import ActivityGearLink from '@/features/activities/components/ActivityGearLink.vue'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { FormDialog } from '@/components/ui/form-dialog'
import { useToasts } from '@/composables/useToasts'
import { isStaleWrite } from '@/services/ifMatch'
import { useGearsByIdsQuery } from '@/features/gears/composables/useGears'
import {
  type ActivityGearOptions,
  useActivityGearOptionsQuery,
  useSetActivityGearMutation,
} from '@/features/activities/composables/useActivityDetail'
import { activityTypeGearTypes } from '@/features/activities/utils/activityType'

const props = defineProps<{
  /** The activity whose gear associations are shown and (owner-only) edited. */
  activity: Activity
}>()

const { t } = useI18n()
const toasts = useToasts()

/** The gear types this activity takes, one gear of each at most; empty when it takes none. */
const gearTypes = computed(() => activityTypeGearTypes(props.activity.activityType))
const gearIds = computed(() => props.activity.gearIds)

const lists = useActivityGearOptionsQuery(gearTypes)
/** The carried gear the loaded lists do not hold: of a type the activity does not take, or newer than the lists. */
const unlistedGearIds = computed(() => {
  if (lists.value.isPending || lists.value.isError) {
    return []
  }
  const listed = new Set(
    Object.values(lists.value.gearsByType).flatMap((gears) => gears.map(({ id }) => id)),
  )
  return gearIds.value.filter((id) => !listed.has(id))
})
const unlistedGears = useGearsByIdsQuery(unlistedGearIds)
/** The gears to pick from: the lists, with the carried gear they do not hold under its own type. */
const options = computed<ActivityGearOptions>(() => ({
  gearsByType: Object.fromEntries(
    gearTypes.value.map((type) => [
      type,
      [
        ...(lists.value.gearsByType[type] ?? []),
        ...unlistedGears.value.gears.filter((gear) => gear.gearType === type),
      ],
    ]),
  ),
  isPending: lists.value.isPending || unlistedGears.value.isPending,
  isError: lists.value.isError || unlistedGears.value.isError,
  refetch: () => {
    lists.value.refetch()
    unlistedGears.value.refetch()
  },
}))
const gearsByType = computed(() => options.value.gearsByType)
/** Whether every gear the picker needs has loaded; until then nothing can be seeded or saved. */
const optionsReady = computed(() => !options.value.isPending && !options.value.isError)

/** The gear type of each carried gear the options know; gear of a type the activity does not take is missing. */
const carriedGearTypes = computed(
  () =>
    new Map(
      gearTypes.value.flatMap((type) =>
        (gearsByType.value[type] ?? [])
          .filter((gear) => gearIds.value.includes(gear.id))
          .map((gear) => [gear.id, type] as const),
      ),
    ),
)
/** Whether the activity carries gear of a type it no longer takes, which saving the picker drops. */
const carriesUnfitGear = computed(
  () => optionsReady.value && gearIds.value.some((id) => !carriedGearTypes.value.has(id)),
)
/** The carried gear in the order of the gear types the activity takes; any other gear last. */
const orderedGearIds = computed(() => {
  const rank = (id: string) => {
    const type = carriedGearTypes.value.get(id)
    return type === undefined ? gearTypes.value.length : gearTypes.value.indexOf(type)
  }
  return [...gearIds.value].sort((a, b) => rank(a) - rank(b))
})

const setGearMutation = useSetActivityGearMutation()
const isSaving = computed(() => setGearMutation.isPending.value)

const isPickerOpen = ref(false)
const isRemoveOpen = ref(false)
/** The gear picked for each gear type the activity takes, or `null` for none. */
const selected = ref<Partial<Record<GearType, string | null>>>({})

const selectedGearIds = computed(() =>
  gearTypes.value.flatMap((type) => selected.value[type] ?? []),
)

// Whether the card has anything to show: the activity takes gear, or carries some
// (e.g. after the activity type changed). Otherwise it is hidden.
const showCard = computed(() => gearTypes.value.length > 0 || gearIds.value.length > 0)
const canSubmit = computed(
  () =>
    optionsReady.value &&
    (selectedGearIds.value.length !== gearIds.value.length ||
      selectedGearIds.value.some((id) => !gearIds.value.includes(id))),
)

/** Whether the open picker was seeded; a retried gear list then keeps what was picked. */
const isSeeded = ref(false)

// Seed the picker with the activity's current gear of each type once per opening, when every gear list has loaded.
watch([isPickerOpen, optionsReady], ([open, ready]) => {
  if (!open) {
    isSeeded.value = false
  } else if (ready && !isSeeded.value) {
    isSeeded.value = true
    selected.value = Object.fromEntries(
      gearTypes.value.map((type) => [
        type,
        (gearsByType.value[type] ?? []).find((gear) => gearIds.value.includes(gear.id))?.id ?? null,
      ]),
    )
  }
})

/** Replaces the activity's gear with the picked gear, then closes the picker. */
async function submitGear(): Promise<void> {
  try {
    await setGearMutation.mutateAsync({ activity: props.activity, gearIds: selectedGearIds.value })
    isPickerOpen.value = false
    toasts.success(t('activities.gear.saveSuccess'))
  } catch (error) {
    if (isStaleWrite(error)) {
      isPickerOpen.value = false
    }
    toasts.error(isStaleWrite(error) ? t('app.staleError') : t('activities.gear.saveError'))
  }
}

/** Removes every gear association from the activity, then closes the dialog. */
async function removeGear(): Promise<void> {
  try {
    await setGearMutation.mutateAsync({ activity: props.activity, gearIds: [] })
    isRemoveOpen.value = false
    toasts.success(t('activities.gear.removeSuccess'))
  } catch (error) {
    if (isStaleWrite(error)) {
      isRemoveOpen.value = false
    }
    toasts.error(isStaleWrite(error) ? t('app.staleError') : t('activities.gear.removeError'))
  }
}
</script>

<template>
  <Card
    v-if="showCard"
    data-testid="activity-gear-card"
    class="flex min-w-0 flex-col gap-3 lg:flex-1"
  >
    <div class="flex items-center justify-between gap-3">
      <h2 class="text-card-heading">{{ t('activities.gear.title') }}</h2>
      <div v-if="gearIds.length > 0" class="flex items-center gap-1">
        <Button
          v-if="gearTypes.length > 0"
          variant="ghost"
          size="sm"
          :aria-label="t('activities.gear.change')"
          @click="isPickerOpen = true"
        >
          <Pencil class="size-4" />
        </Button>
        <Button
          variant="ghostDestructive"
          size="sm"
          :aria-label="t('activities.gear.remove')"
          @click="isRemoveOpen = true"
        >
          <Trash2 class="size-4" />
        </Button>
      </div>
    </div>

    <div v-if="gearIds.length > 0" class="flex flex-col gap-2">
      <ActivityGearLink v-for="id in orderedGearIds" :key="id" :gear-id="id" />
    </div>

    <div v-else class="flex flex-col items-start gap-3">
      <p class="text-hint">{{ t('activities.gear.notSet') }}</p>
      <Button v-if="gearTypes.length > 0" variant="outline" size="sm" @click="isPickerOpen = true">
        <Plus class="size-4" />
        {{ t('activities.gear.add') }}
      </Button>
    </div>

    <!-- Add / change gear -->
    <FormDialog
      v-model:open="isPickerOpen"
      :title="gearIds.length > 0 ? t('activities.gear.changeTitle') : t('activities.gear.addTitle')"
      :submit-label="t('activities.gear.save')"
      :cancel-label="t('activities.gear.cancel')"
      :close-label="t('activities.gear.close')"
      :submitting="isSaving"
      :can-submit="canSubmit"
      @submit="submitGear"
    >
      <ActivityGearFields
        v-model="selected"
        :gear-types="gearTypes"
        :options="options"
        :disabled="isSaving"
      />
      <p v-if="carriesUnfitGear" class="text-hint">
        {{ t('activities.gear.unfitDropped') }}
      </p>
    </FormDialog>

    <!-- Remove gear -->
    <ConfirmDialog
      v-model:open="isRemoveOpen"
      :title="t('activities.gear.removeTitle')"
      :description="t('activities.gear.removeBody')"
      :confirm-label="t('activities.gear.remove')"
      :cancel-label="t('activities.gear.cancel')"
      :close-label="t('activities.gear.close')"
      :pending="isSaving"
      @confirm="removeGear"
    />
  </Card>
</template>
