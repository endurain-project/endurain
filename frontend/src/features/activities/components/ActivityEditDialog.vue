<script setup lang="ts">
import { computed, reactive, ref, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import type {
  Activity,
  ActivityEditInput,
  ActivitySummary,
  ActivityType,
  ActivityVisibility,
} from '@/features/activities/types'

import ActivityRatingFields from '@/features/activities/components/ActivityRatingFields.vue'
import ActivityMeasuredFields from '@/features/activities/components/ActivityMeasuredFields.vue'
import ActivitySameEffortAlert from '@/features/activities/components/ActivitySameEffortAlert.vue'
import ActivityTypeOptions from '@/features/activities/components/ActivityTypeOptions.vue'
import { Button } from '@/components/ui/button'
import { ErrorState } from '@/components/ui/error-state'
import { FormDialog } from '@/components/ui/form-dialog'
import { FormField } from '@/components/ui/form-field'
import { Input } from '@/components/ui/input'
import { LoadingState } from '@/components/ui/loading-state'
import { MarkdownEditor } from '@/components/ui/markdown-editor'
import { Select } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { isStaleWrite } from '@/services/ifMatch'
import { isProblem } from '@/services/problems'
import { useToasts } from '@/composables/useToasts'
import { required } from '@/utils/validators'
import {
  useDisplayUnits,
  useEditActivityMutation,
  useFullActivityReader,
} from '@/features/activities/composables/useActivityDetail'
import { nearestFeeling, nearestRpe } from '@/features/activities/utils/ratings'
import {
  ACTIVITY_TYPE_LABEL_KEYS,
  activityTypeIsMultisport,
  isActivityType,
} from '@/features/activities/utils/activityType'
import {
  convertDistanceText,
  distanceInputText,
  isManualEntry,
  measuredChanges,
  measuredValuesFromActivity,
  parseMeasured,
  resolveEntryTimeZone,
  type MeasuredEdit,
  type MeasuredFormValues,
} from '@/features/activities/utils/manualEntry'

/** The fields the form holds directly; the measured ones have their own form values. */
type EditFormValues = Required<
  Omit<ActivityEditInput, keyof MeasuredEdit | 'workoutRpe' | 'workoutFeeling'>
>

const props = defineProps<{
  /**
   * The activity being edited. A list row has no private notes, so the dialog reads the full
   * activity when it opens; a full activity (from the detail page) seeds the form as it is.
   */
  activity: ActivitySummary | Activity
}>()

const open = defineModel<boolean>('open', { required: true })

const { t } = useI18n()
const toasts = useToasts()
const units = useDisplayUnits()

const editMutation = useEditActivityMutation()
const isSaving = computed(() => editMutation.isPending.value)

/** Whether the activity is the full read, which carries the private notes. */
function isFullActivity(activity: ActivitySummary | Activity): activity is Activity {
  return 'privateNotes' in activity
}

/** Projects an activity onto the editable form values; a summary has none of the owner's fields. */
function toFormValues(activity: ActivitySummary | Activity): EditFormValues {
  return {
    name: activity.name,
    activityType: activity.activityType,
    description: activity.description ?? '',
    privateNotes: isFullActivity(activity) ? (activity.privateNotes ?? '') : '',
    visibility: activity.visibility,
    isHidden: activity.isHidden,
    excludedFromThresholds: isFullActivity(activity) && activity.excludedFromThresholds,
    hideStartTime: activity.privacy.hideStartTime,
    hideLocation: activity.privacy.hideLocation,
    hideMap: activity.privacy.hideMap,
    hideHr: activity.privacy.hideHr,
    hidePower: activity.privacy.hidePower,
    hideCadence: activity.privacy.hideCadence,
    hideElevation: activity.privacy.hideElevation,
    hideSpeed: activity.privacy.hideSpeed,
    hidePace: activity.privacy.hidePace,
    hideLaps: activity.privacy.hideLaps,
    hideWorkoutSetsSteps: activity.privacy.hideWorkoutSetsSteps,
    hideGear: activity.privacy.hideGear,
    hidePhotos: activity.privacy.hidePhotos,
    hideCalories: activity.privacy.hideCalories,
  }
}

const form = reactive<EditFormValues>(toFormValues(props.activity))

const readFullActivity = useFullActivityReader()
/**
 * The full activity the form was filled from, whose version goes out as `If-Match`, or `null` while
 * loading. It is not replaced when a newer copy arrives while the dialog is open, so saving a form
 * built from an older copy is refused as stale instead of overwriting the newer change.
 */
const source = shallowRef<Activity | null>(isFullActivity(props.activity) ? props.activity : null)
const loadFailed = ref(false)

/**
 * Reads the measured fields of an activity in the user's units and the timezone it was recorded in.
 *
 * @param activity - The activity the form is filled from.
 * @returns The form values.
 */
function seededMeasuredValues(activity: ActivitySummary): MeasuredFormValues {
  return measuredValuesFromActivity(activity, units.value, resolveEntryTimeZone(activity.timezone))
}

/** Whether the activity is an entry by hand no recording has measured, whose measured fields can be edited. */
const isManual = computed(() => source.value !== null && isManualEntry(source.value))
/** IANA timezone the start is a wall clock in: the one the activity was recorded in. */
const timeZone = computed(() => resolveEntryTimeZone(source.value?.timezone))
/** The measured fields as the form edits them. */
const measured = ref<MeasuredFormValues>(seededMeasuredValues(props.activity))
/** The measured fields as they were filled in, to tell which ones the athlete changed. */
const seededMeasured = shallowRef<MeasuredFormValues>({ ...measured.value })
/** The stored value of the level picked for the perceived effort and the feeling; `null` for none. */
const ratings = reactive<{ rpe: number | null; feeling: number | null }>({
  rpe: null,
  feeling: null,
})
/** The ratings as they were seeded, to tell which ones the athlete changed. */
const seededRatings = shallowRef<{ rpe: number | null; feeling: number | null }>({
  rpe: null,
  feeling: null,
})
/** Whether a save was tried, which is when the measured fields that fail show it. */
const attempted = ref(false)
/** The activity the server found to be the same effort as the new time, or `null`. */
const conflictActivityId = ref<string | null>(null)
/** Counts openings and retries so a read that finishes after the dialog moved on is dropped. */
let loadToken = 0

const isLoading = computed(() => source.value === null)

/**
 * Fills the measured fields from the activity.
 *
 * @param activity - The activity the form is filled from.
 */
function seedMeasured(activity: ActivitySummary): void {
  const values = seededMeasuredValues(activity)
  measured.value = { ...values }
  seededMeasured.value = values
  attempted.value = false
  conflictActivityId.value = null
}

/**
 * Fills the ratings from the activity.
 *
 * @param activity - The activity the form is filled from.
 */
function seedRatings(activity: ActivitySummary): void {
  const values = {
    rpe: activity.workoutRpe === null ? null : nearestRpe(activity.workoutRpe),
    feeling: activity.workoutFeeling === null ? null : nearestFeeling(activity.workoutFeeling),
  }
  Object.assign(ratings, values)
  seededRatings.value = values
}

/**
 * Fills the form from the full activity: the one the dialog was given, or the one it reads for a
 * list row. Runs each time the dialog opens, so reopening after a cache update (or cancel) starts
 * from the server-authoritative values.
 */
async function loadAndSeed(): Promise<void> {
  const token = ++loadToken
  source.value = null
  loadFailed.value = false
  nameTouched.value = false
  if (isFullActivity(props.activity)) {
    source.value = props.activity
    Object.assign(form, toFormValues(props.activity))
    seedMeasured(props.activity)
    seedRatings(props.activity)
    return
  }
  try {
    const full = await readFullActivity(props.activity.id)
    if (token !== loadToken) {
      return
    }
    if (full === null) {
      loadFailed.value = true
      return
    }
    source.value = full
    Object.assign(form, toFormValues(full))
    seedMeasured(full)
    seedRatings(full)
  } catch {
    if (token === loadToken) {
      loadFailed.value = true
    }
  }
}

watch(open, (isOpen) => {
  if (isOpen) {
    void loadAndSeed()
  } else {
    loadToken += 1
  }
})

/** A leg takes its privacy from its multisport activity, so the form does not edit it. */
const isLeg = computed(() => props.activity.parentActivityId !== null)
/** A multisport activity's type is its legs', so the form does not edit it. */
const isMultisport = computed(() => activityTypeIsMultisport(props.activity.activityType))

/**
 * The activity types to pick from. Multisport is the server's to set: it is offered only for the
 * multisport activity itself, as the one (disabled) option.
 */
const activityTypes = computed(() =>
  Object.keys(ACTIVITY_TYPE_LABEL_KEYS)
    .filter(isActivityType)
    .filter((type) => activityTypeIsMultisport(type) === isMultisport.value),
)

const visibilityOptions: { value: ActivityVisibility; labelKey: string }[] = [
  { value: 'public', labelKey: 'activities.visibility.public' },
  { value: 'followers', labelKey: 'activities.visibility.followers' },
  { value: 'private', labelKey: 'activities.visibility.private' },
]

/** The per-metric "hide from others" toggles. */
const privacyFields = [
  { key: 'hideStartTime', labelKey: 'activities.edit.hideStartTime' },
  { key: 'hideLocation', labelKey: 'activities.edit.hideLocation' },
  { key: 'hideMap', labelKey: 'activities.edit.hideMap' },
  { key: 'hideHr', labelKey: 'activities.edit.hideHr' },
  { key: 'hidePower', labelKey: 'activities.edit.hidePower' },
  { key: 'hideCadence', labelKey: 'activities.edit.hideCadence' },
  { key: 'hideElevation', labelKey: 'activities.edit.hideElevation' },
  { key: 'hideSpeed', labelKey: 'activities.edit.hideSpeed' },
  { key: 'hidePace', labelKey: 'activities.edit.hidePace' },
  { key: 'hideLaps', labelKey: 'activities.edit.hideLaps' },
  { key: 'hideWorkoutSetsSteps', labelKey: 'activities.edit.hideWorkoutSetsSteps' },
  { key: 'hideGear', labelKey: 'activities.edit.hideGear' },
  { key: 'hidePhotos', labelKey: 'activities.edit.hidePhotos' },
  { key: 'hideCalories', labelKey: 'activities.edit.hideCalories' },
] as const

/** The form fields the server owns for a leg: its privacy. */
const PRIVACY_FORM_KEYS = [
  'visibility',
  'isHidden',
  ...privacyFields.map((field) => field.key),
] as const

/** The fields to send: the form, minus what the server refuses for a leg or a multisport activity. */
function editInput(): ActivityEditInput {
  const input: ActivityEditInput = { ...form }
  if (isLeg.value) {
    for (const key of PRIVACY_FORM_KEYS) {
      delete input[key]
    }
  }
  if (isMultisport.value) {
    delete input.activityType
    delete input.excludedFromThresholds
  }
  return input
}

/**
 * Picks another sport. A distance the athlete has not typed is shown again in the unit of the new
 * sport from the stored metres, so it never drifts through rounding and is never sent; a typed
 * distance is converted so it means the same in the new unit.
 *
 * @param to - The sport the athlete picked.
 */
function changeActivityType(to: ActivityType): void {
  const from = form.activityType
  form.activityType = to
  const current = source.value
  if (!isManual.value || current === null) {
    return
  }
  if (measured.value.distance === seededMeasured.value.distance) {
    const distance = distanceInputText(current.distance, to, units.value)
    measured.value = { ...measured.value, distance }
    seededMeasured.value = { ...seededMeasured.value, distance }
  } else {
    measured.value = {
      ...measured.value,
      distance: convertDistanceText(measured.value.distance, from, to, units.value),
    }
  }
}

/** The seconds of the stored start, which the minute-precision time input cannot show. */
const storedStart = computed(() =>
  source.value?.startTime
    ? { seconds: new Date(source.value.startTime).getUTCSeconds(), timeZone: timeZone.value }
    : undefined,
)

const measuredResult = computed(() =>
  parseMeasured(measured.value, {
    activityType: form.activityType,
    units: units.value,
    timeZone: timeZone.value,
  }),
)
/** What the athlete changed of the measured fields, and what cannot be changed that way; `null` when they fail. */
const measuredChange = computed(() =>
  measuredResult.value.parsed === null
    ? null
    : measuredChanges(
        measured.value,
        seededMeasured.value,
        measuredResult.value.parsed,
        storedStart.value,
      ),
)
const measuredErrors = computed(() =>
  isManual.value && attempted.value
    ? { ...measuredResult.value.errors, ...measuredChange.value?.errors }
    : {},
)

/**
 * The ratings the athlete changed: the stored value of the level they picked, or `null` for "Not
 * set". One they left as seeded is `undefined`, so a value shown as the nearest level is not
 * rewritten and one a reprocess filled in meanwhile is not overwritten.
 */
const ratingChanges = computed(() => ({
  workoutRpe: ratings.rpe === seededRatings.value.rpe ? undefined : ratings.rpe,
  workoutFeeling: ratings.feeling === seededRatings.value.feeling ? undefined : ratings.feeling,
}))

const validateName = required<string>(t('activities.edit.nameRequired'))
const nameTouched = ref(false)
const nameError = computed(() =>
  nameTouched.value ? (validateName(form.name) ?? undefined) : undefined,
)
const canSubmit = computed(() => !isLoading.value && validateName(form.name) === null)

/** Persists the edited fields, then closes the dialog. */
async function submit(): Promise<void> {
  nameTouched.value = true
  attempted.value = true
  conflictActivityId.value = null
  const current = source.value
  if (!canSubmit.value || current === null) {
    return
  }
  if (isManual.value && Object.keys(measuredErrors.value).length > 0) {
    return
  }
  try {
    await editMutation.mutateAsync({
      id: current.id,
      input: {
        ...editInput(),
        ...(isManual.value ? measuredChange.value?.changes : {}),
        ...ratingChanges.value,
      },
      version: current.version,
    })
    open.value = false
    toasts.success(t('activities.edit.success'))
  } catch (error) {
    // 412 is not a failure to save, it is a refusal to overwrite: the form was
    // built from a copy that someone else has since changed. Saying so lets the
    // user reopen the (now refreshed) activity instead of retrying blindly.
    if (isStaleWrite(error)) {
      open.value = false
      toasts.error(t('activities.edit.staleError'))
      return
    }
    // The same effort as the new time, or a recording that measured the activity since the form was filled:
    // different 409s, told apart by their problem. The failed save already refreshed the activity.
    if (isProblem(error, 'same-effort-exists') && error.activityId !== null) {
      conflictActivityId.value = error.activityId
      return
    }
    if (isProblem(error, 'measured-by-recording')) {
      open.value = false
      toasts.error(t('activities.edit.measuredByRecording'))
      return
    }
    toasts.error(t('activities.edit.error'))
  }
}
</script>

<template>
  <FormDialog
    v-model:open="open"
    :title="t('activities.edit.title')"
    :submit-label="t('activities.edit.save')"
    :cancel-label="t('activities.edit.cancel')"
    :close-label="t('activities.edit.close')"
    :submitting="isSaving"
    :can-submit="canSubmit"
    content-class="sm:max-w-2xl"
    @submit="submit"
  >
    <ErrorState v-if="isLoading && loadFailed" class="py-4" :title="t('activities.edit.loadError')">
      <template #action>
        <Button type="button" variant="outline" size="sm" @click="loadAndSeed()">
          {{ t('app.error.retry') }}
        </Button>
      </template>
    </ErrorState>
    <LoadingState v-else-if="isLoading" class="py-4" :label="t('activities.edit.loading')" />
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

      <FormField :label="t('activities.edit.type')">
        <template #default="{ fieldId }">
          <Select
            :id="fieldId"
            :model-value="form.activityType"
            class="w-full"
            :disabled="isSaving || isMultisport"
            @update:model-value="changeActivityType"
          >
            <ActivityTypeOptions :types="activityTypes" />
          </Select>
        </template>
      </FormField>

      <div v-if="isManual" class="flex flex-col gap-2 border-t border-border pt-3">
        <p class="text-hint">{{ t('activities.edit.measuredHint') }}</p>
        <ActivityMeasuredFields
          v-model="measured"
          :activity-type="form.activityType"
          :units="units"
          :time-zone="timeZone"
          :errors="measuredErrors"
          :disabled="isSaving"
        />
      </div>

      <ActivityRatingFields
        v-model:rpe="ratings.rpe"
        v-model:feeling="ratings.feeling"
        :disabled="isSaving"
      />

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

      <div v-if="!isMultisport" class="flex flex-col gap-1">
        <Switch v-model="form.excludedFromThresholds" :disabled="isSaving">
          {{ t('activities.edit.excludedFromThresholds') }}
        </Switch>
        <p class="text-hint">{{ t('activities.edit.excludedFromThresholdsHint') }}</p>
      </div>

      <FormField :label="t('activities.edit.visibility')">
        <template #default="{ fieldId }">
          <Select
            :id="fieldId"
            v-model="form.visibility"
            class="w-full"
            :disabled="isSaving || isLeg"
          >
            <option v-for="opt in visibilityOptions" :key="opt.value" :value="opt.value">
              {{ t(opt.labelKey) }}
            </option>
          </Select>
        </template>
      </FormField>

      <Switch v-model="form.isHidden" :disabled="isSaving || isLeg">{{
        t('activities.edit.isHidden')
      }}</Switch>

      <div class="border-t border-border pt-4">
        <fieldset class="flex flex-col gap-2">
          <legend class="mb-1 text-meta font-medium text-foreground">
            {{ t('activities.edit.privacyTitle') }}
          </legend>
          <p v-if="isLeg" class="text-hint">{{ t('activities.edit.legPrivacyNote') }}</p>
          <p v-else-if="isMultisport" class="text-hint">
            {{ t('activities.edit.multisportPrivacyNote') }}
          </p>
          <div class="grid grid-cols-1 gap-x-6 sm:grid-cols-2">
            <Switch
              v-for="field in privacyFields"
              :key="field.key"
              v-model="form[field.key]"
              :disabled="isSaving || isLeg"
            >
              {{ t(field.labelKey) }}
            </Switch>
          </div>
        </fieldset>
      </div>
    </div>
  </FormDialog>
</template>
