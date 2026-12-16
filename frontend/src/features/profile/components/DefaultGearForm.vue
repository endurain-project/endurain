<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { LoaderCircle } from '@lucide/vue'

import type { DefaultGear, DefaultGearValues } from '@/features/profile/types'
import type { GearOptionsByType } from '@/features/profile/composables/useDefaultGear'
import type { ActivityType } from '@/features/activities/types'
import type { Gear, GearType } from '@/features/gears/types'

import { Button } from '@/components/ui/button'
import { FormField } from '@/components/ui/form-field'
import { Select } from '@/components/ui/select'
import { useForm } from '@/composables/useForm'
import { isStaleWrite } from '@/services/ifMatch'
import { useToasts } from '@/composables/useToasts'
import { useUpdateDefaultGearMutation } from '@/features/profile/composables/useDefaultGear'
import { DEFAULT_GEAR_GROUPS } from '@/features/profile/utils/defaultGearFields'
import {
  activityTypeGearTypes,
  presentActivityType,
} from '@/features/activities/utils/activityType'
import { presentGearType } from '@/features/gears/utils/gearType'

const props = defineProps<{
  /** The loaded default-gear record; seeds the form (mounted only after load). */
  defaultGear: DefaultGear
  /** Gears keyed by type, populating each activity's selectors. */
  options: GearOptionsByType
}>()

const { t } = useI18n()
const toasts = useToasts()
const updateMutation = useUpdateDefaultGearMutation()

/** The gears offered for a given gear type (empty when none exist). */
function gearsForType(gearType: GearType): Gear[] {
  return props.options[gearType] ?? []
}

/**
 * Projects the loaded record onto one selector per activity type and gear type it takes, each holding the default
 * gear of that type, or `null`.
 *
 * @param gear - The loaded default gear.
 * @returns The selector values.
 */
function toFormValues(gear: DefaultGear): DefaultGearValues {
  return Object.fromEntries(
    DEFAULT_GEAR_GROUPS.flatMap((group) => group.activityTypes).map((activityType) => {
      const gearIds = gear.assignments[activityType] ?? []
      return [
        activityType,
        Object.fromEntries(
          activityTypeGearTypes(activityType).map((gearType) => [
            gearType,
            gearsForType(gearType).find((option) => gearIds.includes(option.id))?.id ?? null,
          ]),
        ),
      ]
    }),
  )
}

/**
 * Persists every activity type's picked gear, an empty list clearing a type's default. The outcome is surfaced as
 * a toast.
 *
 * @param values - The selector values.
 */
async function submitForm(values: DefaultGearValues): Promise<void> {
  const assignments = Object.fromEntries(
    Object.entries(values).map(([activityType, byGearType]) => [
      activityType,
      Object.values(byGearType ?? {}).filter((gearId): gearId is string => gearId !== null),
    ]),
  )
  try {
    await updateMutation.mutateAsync({ ...props.defaultGear, assignments })
    toasts.success(t('settings.profile.defaultGear.saveSuccess'))
  } catch (error) {
    toasts.error(
      isStaleWrite(error) ? t('app.staleError') : t('settings.profile.defaultGear.saveError'),
    )
  }
}

const { values, isSubmitting, handleSubmit } = useForm<DefaultGearValues>({
  initialValues: toFormValues(props.defaultGear),
  onSubmit: submitForm,
})

/**
 * Sets the default gear of one gear type for an activity type.
 *
 * @param activityType - The activity type.
 * @param gearType - The gear type the selector edits.
 * @param gearId - The picked gear, or `null` for none.
 */
function pickGear(activityType: ActivityType, gearType: GearType, gearId: string | null): void {
  values[activityType] = { ...values[activityType], [gearType]: gearId }
}
</script>

<template>
  <form class="flex flex-col gap-3" novalidate @submit.prevent="handleSubmit">
    <div class="grid gap-x-6 gap-y-5 sm:grid-cols-2 lg:grid-cols-3">
      <div v-for="group in DEFAULT_GEAR_GROUPS" :key="group.titleKey" class="flex flex-col gap-2">
        <p class="text-caption">{{ t(group.titleKey) }}</p>
        <template v-for="activityType in group.activityTypes" :key="activityType">
          <FormField
            v-for="gearType in activityTypeGearTypes(activityType)"
            :key="`${activityType}-${gearType}`"
            :label="
              activityTypeGearTypes(activityType).length > 1
                ? t('settings.profile.defaultGear.activityGear', {
                    activity: t(presentActivityType(activityType).labelKey),
                    gear: t(presentGearType(gearType).labelKey),
                  })
                : t(presentActivityType(activityType).labelKey)
            "
          >
            <template #default="{ fieldId }">
              <Select
                :id="fieldId"
                :model-value="values[activityType]?.[gearType] ?? null"
                :disabled="isSubmitting"
                @update:model-value="
                  (gearId: string | null) => pickGear(activityType, gearType, gearId)
                "
              >
                <option :value="null">{{ t('settings.profile.defaultGear.notDefined') }}</option>
                <option v-for="gear in gearsForType(gearType)" :key="gear.id" :value="gear.id">
                  {{ gear.nickname }}
                </option>
              </Select>
            </template>
          </FormField>
        </template>
      </div>
    </div>

    <div class="flex justify-begin">
      <Button type="submit" class="w-full sm:w-auto" :disabled="isSubmitting">
        <LoaderCircle v-if="isSubmitting" class="size-4 animate-spin" aria-hidden="true" />
        {{
          isSubmitting
            ? t('settings.profile.defaultGear.saving')
            : t('settings.profile.defaultGear.save')
        }}
      </Button>
    </div>
  </form>
</template>
