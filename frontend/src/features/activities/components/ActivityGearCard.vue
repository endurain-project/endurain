<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Pencil, Plus, Trash2 } from '@lucide/vue'

import type { Activity } from '@/features/activities/types'
import type { GearType } from '@/features/gears/types'

import ActivityGearLink from '@/features/activities/components/ActivityGearLink.vue'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { FormDialog } from '@/components/ui/form-dialog'
import { FormField } from '@/components/ui/form-field'
import { Select } from '@/components/ui/select'
import { useToasts } from '@/composables/useToasts'
import { isStaleWrite } from '@/services/ifMatch'
import {
  useActivityGearOptionsQuery,
  useSetActivityGearMutation,
} from '@/features/activities/composables/useActivityDetail'
import { activityTypeGearTypes } from '@/features/activities/utils/activityType'
import { presentGearType } from '@/features/gears/utils/gearType'

const props = defineProps<{
  /** The activity whose gear associations are shown and (owner-only) edited. */
  activity: Activity
}>()

const { t } = useI18n()
const toasts = useToasts()

/** The gear types this activity takes, one gear of each at most; empty when it takes none. */
const gearTypes = computed(() => activityTypeGearTypes(props.activity.activityType))
const gearIds = computed(() => props.activity.gearIds)

const options = useActivityGearOptionsQuery(gearTypes)
const hasOptions = computed(() =>
  gearTypes.value.some((type) => (options.value[type] ?? []).length > 0),
)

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
    selectedGearIds.value.length !== gearIds.value.length ||
    selectedGearIds.value.some((id) => !gearIds.value.includes(id)),
)

// Re-seed the picker with the activity's current gear of each type each time it opens.
watch(isPickerOpen, (open) => {
  if (open) {
    selected.value = Object.fromEntries(
      gearTypes.value.map((type) => [
        type,
        (options.value[type] ?? []).find((gear) => gearIds.value.includes(gear.id))?.id ?? null,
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
  <Card v-if="showCard" class="flex flex-col gap-3">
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
      <ActivityGearLink v-for="id in gearIds" :key="id" :gear-id="id" />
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
      <FormField v-for="type in gearTypes" :key="type" :label="t(presentGearType(type).labelKey)">
        <template #default="{ fieldId }">
          <Select
            :id="fieldId"
            :model-value="selected[type] ?? null"
            :disabled="isSaving"
            @update:model-value="(gearId: string | null) => (selected[type] = gearId)"
          >
            <option :value="null">{{ t('activities.gear.notSet') }}</option>
            <option v-for="gear in options[type] ?? []" :key="gear.id" :value="gear.id">
              {{ gear.nickname }}
            </option>
          </Select>
        </template>
      </FormField>
      <p v-if="!hasOptions" class="text-hint">{{ t('activities.gear.noGears') }}</p>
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
