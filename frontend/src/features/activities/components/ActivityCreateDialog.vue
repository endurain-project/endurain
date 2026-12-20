<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'

import type { ActivityType, ActivityVisibility } from '@/features/activities/types'
import type { GearType } from '@/features/gears/types'

import ActivityGearFields from '@/features/activities/components/ActivityGearFields.vue'
import ActivityMeasuredFields from '@/features/activities/components/ActivityMeasuredFields.vue'
import ActivitySameEffortAlert from '@/features/activities/components/ActivitySameEffortAlert.vue'
import { FormDialog } from '@/components/ui/form-dialog'
import { FormField } from '@/components/ui/form-field'
import { inputFieldClass, Input } from '@/components/ui/input'
import { LoadingState } from '@/components/ui/loading-state'
import { MarkdownEditor } from '@/components/ui/markdown-editor'
import { Select } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { useToasts } from '@/composables/useToasts'
import { isProblem, retryWaitMessage } from '@/services/problems'
import { required } from '@/utils/validators'
import { useProfileQuery } from '@/features/profile/composables/useProfile'
import {
  useActivityGearOptionsQuery,
  useCreateManualActivityMutation,
  useDisplayUnits,
} from '@/features/activities/composables/useActivityDetail'
import {
  ACTIVITY_TYPE_LABEL_KEYS,
  activityTypeGearTypes,
  activityTypeIsMultisport,
  isActivityType,
  presentActivityType,
  sortActivityTypesByLabel,
} from '@/features/activities/utils/activityType'
import {
  convertDistanceText,
  emptyMeasuredValues,
  parseMeasured,
  parseRating,
  resolveEntryTimeZone,
  type MeasuredFormValues,
} from '@/features/activities/utils/manualEntry'

const open = defineModel<boolean>('open', { required: true })

const { t, locale } = useI18n()
const toasts = useToasts()
const router = useRouter()
const units = useDisplayUnits()

const createMutation = useCreateManualActivityMutation()
const isSaving = computed(() => createMutation.isPending.value)

/** The athlete's profile, which names the timezone the start is a wall clock in. */
const profile = useProfileQuery()
const isLoading = computed(() => profile.isPending.value)
const timeZone = computed(() => resolveEntryTimeZone(profile.data.value?.timezone))

/**
 * Reads the text of an input, which stays a string whatever the input type (`v-model` turns a number input's into a number).
 *
 * @param event - The input event.
 * @returns The input's text.
 */
function inputText(event: Event): string {
  return (event.target as HTMLInputElement).value
}

/** The lowest and highest perceived effort the server takes. */
const RPE_RANGE = { min: 10, max: 100 } as const
/** The lowest and highest feeling the server takes. */
const FEELING_RANGE = { min: 0, max: 100 } as const

/** The form's own fields; what an activity measured is in {@link measured}. */
interface CreateFormValues {
  name: string
  activityType: ActivityType
  description: string
  privateNotes: string
  /** `''` leaves the visibility to the athlete's privacy defaults. */
  visibility: ActivityVisibility | ''
  workoutRpe: string
  workoutFeeling: string
}

/**
 * The pristine form values.
 *
 * @returns The values a new entry starts from.
 */
function emptyForm(): CreateFormValues {
  return {
    name: '',
    activityType: 'run',
    description: '',
    privateNotes: '',
    visibility: '',
    workoutRpe: '',
    workoutFeeling: '',
  }
}

const form = reactive<CreateFormValues>(emptyForm())
const measured = ref<MeasuredFormValues>(emptyMeasuredValues(timeZone.value))
const useDefaultGear = ref(true)
const selectedGear = ref<Partial<Record<GearType, string | null>>>({})
/** Whether a submit was tried, which is when the fields that fail show it. */
const attempted = ref(false)
/** The activity the server found to be the same effort, or `null`. */
const conflictActivityId = ref<string | null>(null)
/** Whether the open dialog was filled in, once the timezone it needs is known. */
const isSeeded = ref(false)

/** Starts a new entry: the form empty, the start now in the athlete's timezone. */
function reset(): void {
  Object.assign(form, emptyForm())
  measured.value = emptyMeasuredValues(timeZone.value)
  useDefaultGear.value = true
  selectedGear.value = {}
  attempted.value = false
  conflictActivityId.value = null
}

watch(
  [open, isLoading],
  ([isOpen, loading]) => {
    if (!isOpen) {
      isSeeded.value = false
    } else if (!loading && !isSeeded.value) {
      isSeeded.value = true
      reset()
    }
  },
  { immediate: true },
)

/** The sports an entry can be: any but multisport, which is made of its legs. */
const activityTypeOptions = computed(() =>
  sortActivityTypesByLabel(
    Object.keys(ACTIVITY_TYPE_LABEL_KEYS)
      .filter(isActivityType)
      .filter((value) => !activityTypeIsMultisport(value)),
    t,
    locale.value,
  ).map((value) => ({ value, labelKey: presentActivityType(value).labelKey })),
)

const visibilityOptions: { value: ActivityVisibility | ''; labelKey: string }[] = [
  { value: '', labelKey: 'activities.create.visibilityDefault' },
  { value: 'public', labelKey: 'activities.visibility.public' },
  { value: 'followers', labelKey: 'activities.visibility.followers' },
  { value: 'private', labelKey: 'activities.visibility.private' },
]

/**
 * Picks another sport: the distance is re-expressed in the unit of the new sport, and the gear of one sport is not the
 * gear of another.
 *
 * @param to - The sport the athlete picked.
 */
function changeActivityType(to: ActivityType): void {
  const from = form.activityType
  form.activityType = to
  measured.value = {
    ...measured.value,
    distance: convertDistanceText(measured.value.distance, from, to, units.value),
  }
  selectedGear.value = {}
}

/** The gear types the sport takes, one gear of each at most; empty when it takes none. */
const gearTypes = computed(() => activityTypeGearTypes(form.activityType))
/** Whether the gear picker shows: the athlete chose their own gear over the default. */
const picksGear = computed(() => gearTypes.value.length > 0 && !useDefaultGear.value)
// Read the gear lists only while the picker is on screen.
const gearOptions = useActivityGearOptionsQuery(
  computed(() => (open.value && picksGear.value ? gearTypes.value : [])),
)
const gearReady = computed(
  () => !picksGear.value || (!gearOptions.value.isPending && !gearOptions.value.isError),
)

const validateName = required<string>(t('activities.edit.nameRequired'))
const nameTouched = ref(false)
const nameError = computed(() =>
  attempted.value || nameTouched.value ? (validateName(form.name) ?? undefined) : undefined,
)

const measuredResult = computed(() =>
  parseMeasured(measured.value, {
    activityType: form.activityType,
    units: units.value,
    timeZone: timeZone.value,
  }),
)
const measuredErrors = computed(() => (attempted.value ? measuredResult.value.errors : {}))

const rpe = computed(() => parseRating(form.workoutRpe, RPE_RANGE.min, RPE_RANGE.max))
const feeling = computed(() =>
  parseRating(form.workoutFeeling, FEELING_RANGE.min, FEELING_RANGE.max),
)
const rpeError = computed(() =>
  attempted.value && rpe.value === null ? t('activities.create.rpeInvalid', RPE_RANGE) : undefined,
)
const feelingError = computed(() =>
  attempted.value && feeling.value === null
    ? t('activities.create.feelingInvalid', FEELING_RANGE)
    : undefined,
)

const canSubmit = computed(() => !isLoading.value && gearReady.value)

/** Creates the activity, then opens it. */
async function submit(): Promise<void> {
  if (isSaving.value) {
    return
  }
  attempted.value = true
  conflictActivityId.value = null
  const parsed = measuredResult.value.parsed
  if (
    validateName(form.name) !== null ||
    parsed === null ||
    rpe.value === null ||
    feeling.value === null ||
    !canSubmit.value
  ) {
    return
  }
  try {
    const created = await createMutation.mutateAsync({
      name: form.name.trim(),
      activityType: form.activityType,
      startTime: parsed.startTime,
      timezone: timeZone.value,
      durationSeconds: parsed.durationSeconds,
      distance: parsed.distance ?? 0,
      elevationGain: parsed.elevationGain,
      calories: parsed.calories,
      workoutRpe: rpe.value.value,
      workoutFeeling: feeling.value.value,
      description: form.description,
      privateNotes: form.privateNotes,
      visibility: form.visibility === '' ? null : form.visibility,
      gearIds: picksGear.value
        ? gearTypes.value.flatMap((type) => selectedGear.value[type] ?? [])
        : null,
    })
    open.value = false
    toasts.success(t('activities.create.success'))
    await router.push({ name: 'activity', params: { id: created.id } })
  } catch (error) {
    // Branch on the problem, not the status: other 409s are not a duplicate.
    if (isProblem(error, 'same-effort-exists') && error.activityId !== null) {
      conflictActivityId.value = error.activityId
      return
    }
    if (isProblem(error, 'validation-failed')) {
      toasts.error(t('activities.create.invalid'))
      return
    }
    toasts.error(retryWaitMessage(error, t) ?? t('activities.create.error'))
  }
}
</script>

<template>
  <FormDialog
    v-model:open="open"
    :title="t('activities.create.title')"
    :submit-label="t('activities.create.submit')"
    :cancel-label="t('activities.create.cancel')"
    :close-label="t('activities.create.close')"
    :submitting="isSaving"
    :can-submit="canSubmit"
    content-class="sm:max-w-2xl"
    @submit="submit"
  >
    <LoadingState v-if="isLoading" class="py-4" :label="t('activities.create.loading')" />
    <div v-else class="flex flex-col gap-3">
      <ActivitySameEffortAlert
        v-if="conflictActivityId !== null"
        :activity-id="conflictActivityId"
        @navigate="open = false"
      />

      <FormField :label="t('activities.edit.name')" :error="nameError" required>
        <template #default="{ fieldId, describedBy, invalid }">
          <Input
            :id="fieldId"
            v-model="form.name"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            class="w-full"
            :maxlength="45"
            :disabled="isSaving"
            @blur="nameTouched = true"
          />
        </template>
      </FormField>

      <FormField :label="t('activities.edit.type')" required>
        <template #default="{ fieldId }">
          <Select
            :id="fieldId"
            :model-value="form.activityType"
            class="w-full"
            :disabled="isSaving"
            @update:model-value="changeActivityType"
          >
            <option v-for="opt in activityTypeOptions" :key="opt.value" :value="opt.value">
              {{ t(opt.labelKey) }}
            </option>
          </Select>
        </template>
      </FormField>

      <ActivityMeasuredFields
        v-model="measured"
        :activity-type="form.activityType"
        :units="units"
        :time-zone="timeZone"
        :errors="measuredErrors"
        :disabled="isSaving"
      />

      <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <FormField
          :label="t('activities.create.rpe')"
          :hint="t('activities.create.rpeHint', RPE_RANGE)"
          :error="rpeError"
        >
          <template #default="{ fieldId, describedBy, invalid }">
            <input
              :id="fieldId"
              :value="form.workoutRpe"
              @input="form.workoutRpe = inputText($event)"
              type="number"
              :min="RPE_RANGE.min"
              :max="RPE_RANGE.max"
              step="1"
              inputmode="numeric"
              :class="inputFieldClass"
              :aria-describedby="describedBy"
              :aria-invalid="invalid"
              :disabled="isSaving"
            />
          </template>
        </FormField>

        <FormField
          :label="t('activities.create.feeling')"
          :hint="t('activities.create.feelingHint', FEELING_RANGE)"
          :error="feelingError"
        >
          <template #default="{ fieldId, describedBy, invalid }">
            <input
              :id="fieldId"
              :value="form.workoutFeeling"
              @input="form.workoutFeeling = inputText($event)"
              type="number"
              :min="FEELING_RANGE.min"
              :max="FEELING_RANGE.max"
              step="1"
              inputmode="numeric"
              :class="inputFieldClass"
              :aria-describedby="describedBy"
              :aria-invalid="invalid"
              :disabled="isSaving"
            />
          </template>
        </FormField>
      </div>

      <FormField :label="t('activities.edit.description')">
        <template #default="{ fieldId }">
          <MarkdownEditor
            :id="fieldId"
            v-model="form.description"
            :rows="3"
            :maxlength="2500"
            :disabled="isSaving"
          />
        </template>
      </FormField>

      <FormField :label="t('activities.edit.privateNotes')">
        <template #default="{ fieldId }">
          <MarkdownEditor
            :id="fieldId"
            v-model="form.privateNotes"
            :rows="3"
            :maxlength="2500"
            :disabled="isSaving"
          />
        </template>
      </FormField>

      <FormField :label="t('activities.edit.visibility')">
        <template #default="{ fieldId }">
          <Select :id="fieldId" v-model="form.visibility" class="w-full" :disabled="isSaving">
            <option v-for="opt in visibilityOptions" :key="opt.value" :value="opt.value">
              {{ t(opt.labelKey) }}
            </option>
          </Select>
        </template>
      </FormField>

      <div v-if="gearTypes.length > 0" class="flex flex-col gap-2">
        <Switch v-model="useDefaultGear" :disabled="isSaving">{{
          t('activities.create.useDefaultGear')
        }}</Switch>
        <ActivityGearFields
          v-if="picksGear"
          v-model="selectedGear"
          :gear-types="gearTypes"
          :options="gearOptions"
          :disabled="isSaving"
        />
      </div>
    </div>
  </FormDialog>
</template>
