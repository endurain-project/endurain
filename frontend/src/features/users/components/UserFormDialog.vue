<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import type { ManagedUser, UserAccessType } from '@/features/users/types'
import type { IdpReauth, StepUpInput } from '@/features/security/types'
import type { IdpStepUpResume } from '@/features/security/composables/useIdpStepUp'
import type { Schemas } from '@/types'

import StepUpDialog from '@/features/security/components/StepUpDialog.vue'
import PasswordInput from '@/features/security/components/PasswordInput.vue'
import PasswordStrengthMeter from '@/features/security/components/PasswordStrengthMeter.vue'
import {
  usePasswordConfirmation,
  usePasswordPolicy,
} from '@/features/security/composables/usePasswordPolicy'
import { FormDialog } from '@/components/ui/form-dialog'
import { FormField } from '@/components/ui/form-field'
import { Input } from '@/components/ui/input'
import { inputFieldClass } from '@/components/ui/input/fieldClasses'
import { Select } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { useForm } from '@/composables/useForm'
import { HttpError } from '@/services/http'
import { isProblem } from '@/services/problems'
import { applyServerFieldErrors } from '@/services/fieldErrors'
import { isStaleWrite } from '@/services/ifMatch'
import {
  isStepUpFailed,
  isStepUpLocked,
  useIdpReauthChallenge,
} from '@/features/security/composables/useIdpStepUp'
import { useAdminStepUp, useResumeOnce } from '@/features/security/composables/useAdminStepUp'
import { LAST_ADMINISTRATOR_TYPE } from '@/features/security/services/security'
import { APPROVAL_PENDING_TYPE } from '@/features/users/services/users'
import { cmToFeetInches } from '@/utils/units'
import { compose, email, maxLength, pattern, required } from '@/utils/validators'
import {
  CURRENCY_OPTIONS,
  DATE_FORMAT_OPTIONS,
  GENDER_OPTIONS,
  heightCmValidator,
  numberRange,
  resolveHeightCm,
  sortLanguageCodes,
  TEXT_MAX,
  TIME_FORMAT_OPTIONS,
  WEEKDAY_OPTIONS,
} from '@/features/users/utils/userFieldOptions'
import { dateFormatExample, timeFormatExample } from '@/features/users/utils/formatExamples'
import { useCreateUserMutation, useUpdateUserMutation } from '@/features/users/composables/useUsers'
import { useMailSettingsQuery } from '@/features/serverSettings/composables/useServerSettings'

const open = defineModel<boolean>('open', { required: true })

const props = withDefaults(
  defineProps<{
    /** The user being edited, or `null`/absent when adding a new one. */
    user?: ManagedUser | null
    /** Whether the edited user is the signed-in administrator, whose email changes only through Security settings. */
    isSelf?: boolean
    /** The identity-provider sign-in the browser just returned from, if any. */
    resume?: IdpStepUpResume | null
  }>(),
  { user: null, isSelf: false, resume: null },
)

const emit = defineEmits<{
  success: [message: string]
  error: [message: string]
}>()

const { t, locale } = useI18n()

const languageCodes = computed(() =>
  sortLanguageCodes((code) => t(`settings.users.form.languages.${code}`), locale.value),
)

const createMutation = useCreateUserMutation()
const updateMutation = useUpdateUserMutation()
const handleIdpChallenge = useIdpReauthChallenge()
const { requirePassword, requireMfa } = useAdminStepUp()

// Changing the email, access type or active flag, or creating an administrator, needs the administrator's
// own step-up, collected by a second dialog over this one.
const isStepUpOpen = ref(false)
const idpReauth = ref<IdpReauth | null>(null)

/**
 * Form shape — the full set of admin-editable user fields. `password` is only
 * used (and required) when adding. Height is captured per unit system (`cm`
 * when metric, `feet`/`inches` when imperial) and reconciled on submit.
 */
interface UserFormValues {
  name: string
  username: string
  email: string
  passwordMode: PasswordMode
  password: string
  confirmPassword: string
  accessType: UserAccessType
  active: boolean
  emailVerified: boolean
  preferredLanguage: Schemas['Language']
  gender: Schemas['Gender']
  units: Schemas['Units']
  weightUnits: 'default' | Schemas['Units']
  currency: Schemas['Currency']
  firstDayOfWeek: Schemas['WeekDay']
  dateFormat: 'automatic' | Schemas['DateFormat']
  timeFormat: 'automatic' | Schemas['TimeFormat']
  city: string
  birthdate: string
  heightCm: number | null
  heightFeet: number | null
  heightInches: number | null
}

/** How a new account gets its password: the user chooses it from an emailed invitation, or the administrator sets it. */
type PasswordMode = 'invitation' | 'password'

/** The pristine values used for "add" and as the reset baseline. */
function defaultValues(): UserFormValues {
  return {
    name: '',
    username: '',
    email: '',
    passwordMode: 'invitation',
    password: '',
    confirmPassword: '',
    accessType: 'regular',
    active: true,
    emailVerified: true,
    preferredLanguage: 'en',
    gender: 'unspecified',
    units: 'metric',
    weightUnits: 'default',
    currency: 'euro',
    firstDayOfWeek: 'monday',
    dateFormat: 'automatic',
    timeFormat: 'automatic',
    city: '',
    birthdate: '',
    heightCm: null,
    heightFeet: null,
    heightInches: null,
  }
}

/**
 * Persists the user, emitting the outcome to the parent and closing on success.
 * A duplicate username/email (`409`) is surfaced as a specific message; other
 * failures fall back to a generic one so the dialog stays open for correction.
 *
 * @param formValues - The validated form values.
 */
async function submitForm(
  formValues: UserFormValues,
  stepUp: StepUpInput | null = null,
): Promise<void> {
  // Nothing changed: skip the request and just close.
  if (props.user && !isDirty.value) {
    open.value = false
    return
  }
  const needsStepUp = props.user
    ? changesSensitiveField(props.user, formValues)
    : formValues.accessType === 'admin'
  if (!stepUp && needsStepUp) {
    isStepUpOpen.value = true
    return
  }
  const city = formValues.city.trim() ? formValues.city.trim() : null
  const birthdate = formValues.birthdate || null
  const height = resolveHeightCm(formValues, props.user?.height ?? null)
  // `v-model.number` leaves a stale '' in place instead of `null` when a
  // cleared field can't parse as a finite number.
  const weightUnits = formValues.weightUnits === 'default' ? null : formValues.weightUnits
  const dateFormat = formValues.dateFormat === 'automatic' ? null : formValues.dateFormat
  const timeFormat = formValues.timeFormat === 'automatic' ? null : formValues.timeFormat
  try {
    if (props.user) {
      await updateMutation.mutateAsync({
        user: props.user,
        stepUp,
        edits: {
          name: formValues.name.trim(),
          username: formValues.username.trim(),
          email: formValues.email.trim(),
          accessType: formValues.accessType,
          active: formValues.active,
          emailVerified: formValues.emailVerified,
          preferredLanguage: formValues.preferredLanguage,
          gender: formValues.gender,
          units: formValues.units,
          weightUnits,
          currency: formValues.currency,
          firstDayOfWeek: formValues.firstDayOfWeek,
          dateFormat,
          timeFormat,
          city,
          birthdate,
          height,
        },
      })
      emit('success', t('settings.users.form.updateSuccess'))
    } else {
      await createMutation.mutateAsync({
        stepUp,
        input: {
          name: formValues.name.trim(),
          username: formValues.username.trim(),
          email: formValues.email.trim(),
          password: invites.value ? undefined : formValues.password,
          accessType: formValues.accessType,
          active: formValues.active,
          emailVerified: formValues.emailVerified,
          preferredLanguage: formValues.preferredLanguage,
          gender: formValues.gender,
          units: formValues.units,
          weightUnits,
          currency: formValues.currency,
          firstDayOfWeek: formValues.firstDayOfWeek,
          dateFormat,
          timeFormat,
          city,
          birthdate,
          height,
        },
      })
      emit(
        'success',
        invites.value
          ? t('settings.users.form.inviteSuccess')
          : t('settings.users.form.createSuccess'),
      )
    }
    isStepUpOpen.value = false
    open.value = false
  } catch (error) {
    const passwordProblem = policyError(error)
    if (handleIdpChallenge(error)) {
      return
    }
    if (isStepUpLocked(error)) {
      emit('error', t('settings.security.stepUp.tooManyAttempts'))
      return
    }
    if (isStepUpFailed(error)) {
      emit('error', t('settings.security.linked.invalidCredentials'))
      return
    }
    if (
      applyServerFieldErrors(error, setErrors, t, FORM_KEYS, {
        height: formValues.units === 'metric' ? 'heightCm' : 'heightFeet',
      })
    ) {
      return
    }
    if (passwordProblem) {
      emit('error', passwordProblem)
    } else if (isStaleWrite(error)) {
      isStepUpOpen.value = false
      open.value = false
      emit('error', t('app.staleError'))
    } else if (error instanceof HttpError && error.type === LAST_ADMINISTRATOR_TYPE) {
      emit('error', t('settings.users.form.lastAdministrator'))
    } else if (error instanceof HttpError && error.type === APPROVAL_PENDING_TYPE) {
      emit('error', t('settings.users.form.approvalPending'))
    } else if (isProblem(error, 'conflict')) {
      // Any other conflict is a username or email another account already uses.
      emit('error', t('settings.users.form.conflict'))
    } else {
      emit('error', t('settings.users.form.saveError'))
    }
  }
}

// Mirror the active unit system into its own ref so the height validators can
// branch on it. They can't read `values.units`: `values` comes from this same
// `useForm(...)` call, so referencing it inside that call's validators would be
// a circular reference TypeScript rejects.
const activeUnits = ref<Schemas['Units']>('metric')

// Same circular-reference constraint as `activeUnits` above: the password
// validator can't read `values.accessType` from the same `useForm(...)` call,
// so the selected access type (which determines the length policy) is
// mirrored into its own ref, kept in sync via the watch below.
const activeAccessType = ref<UserAccessType>('regular')

// The policy follows the selected access type.
const {
  hint: passwordHint,
  validate: validatePassword,
  policyError,
} = usePasswordPolicy(activeAccessType)

// Same constraint again: whether the new account is invited to choose its own password (which needs mail and
// an active account) is mirrored into a ref for the password validators, kept in sync via the watch below.
const invites = ref(false)

const FORM_KEYS = [
  'name',
  'username',
  'email',
  'password',
  'accessType',
  'city',
  'birthdate',
  'heightCm',
  'heightFeet',
] as const

const {
  values,
  errors,
  isValid,
  isSubmitting,
  handleSubmit,
  handleBlur,
  reset,
  isDirty,
  markPristine,
  setErrors,
} = useForm<UserFormValues>({
  initialValues: defaultValues(),
  validators: {
    name: compose(
      required<string>(t('settings.users.form.nameRequired')),
      maxLength(TEXT_MAX, t('settings.users.form.nameTooLong')),
    ),
    username: compose(
      required<string>(t('settings.users.form.usernameRequired')),
      maxLength(TEXT_MAX, t('settings.users.form.usernameTooLong')),
      pattern(/^[a-zA-Z0-9._-]+$/, t('settings.users.form.usernameInvalid')),
    ),
    email: compose(
      required<string>(t('settings.users.form.emailRequired')),
      email(t('settings.users.form.emailInvalid')),
    ),
    // Password is required only when creating; edits never change it here, so
    // the validator passes (returns null) in edit mode where the field is hidden.
    password: (value: string) =>
      props.user || invites.value
        ? null
        : compose(
            required<string>(t('settings.users.form.passwordRequired')),
            validatePassword,
          )(value),
    // Required only when creating; the mismatch itself is surfaced via the
    // `passwordsMatch`/`confirmPasswordError` computeds below (a validator here
    // can't safely read the sibling `password` field — see `values` note above).
    confirmPassword: (value: string) =>
      props.user || invites.value
        ? null
        : required<string>(t('settings.users.form.confirmPasswordRequired'))(value),
    heightCm: heightCmValidator(t('settings.users.form.heightInvalid')),
    // Height is captured per unit system and only the active system's inputs
    // are rendered. Skip the imperial validators in metric mode (and vice
    // versa) so a hidden field's seed value can't silently fail validation and
    // disable submit with no visible error.
    heightFeet: (value: number | null) =>
      activeUnits.value === 'metric'
        ? null
        : numberRange(10, t('settings.users.form.feetInvalid'))(value),
    heightInches: (value: number | null) =>
      activeUnits.value === 'metric'
        ? null
        : numberRange(11, t('settings.users.form.inchesInvalid'))(value),
  },
  onSubmit: (formValues) => submitForm(formValues),
})

const isEditing = computed(() => props.user !== null)
const mailSettings = useMailSettingsQuery()
const mailConfigured = computed(() => mailSettings.data.value?.emailStatus.configured === true)
// An invitation activates the account when its owner chooses a password, so an inactive account cannot take one.
const invitationAvailable = computed(() => mailConfigured.value && values.active)
const isMetric = computed(() => values.units === 'metric')

const { matches: confirmationMatches, error: confirmPasswordError } = usePasswordConfirmation(
  () => values.password,
  () => values.confirmPassword,
)
// Only relevant when creating: the password fields are hidden on edit.
const passwordsMatch = computed(() => isEditing.value || invites.value || confirmationMatches.value)
const asksForPassword = computed(() => !isEditing.value && !invites.value)

// Keep `activeUnits` in step with the unit selector so the height validators
// re-run against the correct system whenever the user toggles units.
watch(
  () => values.units,
  (units) => {
    activeUnits.value = units
  },
  { immediate: true },
)
// Keep `invites` in step with the mail configuration, the active flag and the chosen password mode.
watch(
  [() => props.user, invitationAvailable, () => values.passwordMode],
  ([user, available, mode]) => {
    invites.value = user === null && available && mode === 'invitation'
  },
  { immediate: true },
)
// Keep `activeAccessType` in step with the access-type selector so the
// password validator re-runs against the correct length policy whenever the
// admin toggles Regular/Admin.
watch(
  () => values.accessType,
  (accessType) => {
    activeAccessType.value = accessType
  },
  { immediate: true },
)
// A changed address stays pending until confirmed unless the admin marks it verified, so editing it
// clears the flag (restoring the stored value when the address is put back). The submitted flag
// refers to the submitted address.
const emailChanged = computed(
  () => props.user !== null && values.email.trim().toLowerCase() !== props.user.email,
)
watch(emailChanged, (changed) => {
  if (props.user) {
    values.emailVerified = changed ? false : props.user.emailVerified
  }
})

/**
 * Whether the edit changes the email, the access type, the active flag, the username or the
 * email-verified flag, the changes the backend asks the administrator's step-up for.
 *
 * @param user - The user as loaded.
 * @param formValues - The submitted form values.
 */
function changesSensitiveField(user: ManagedUser, formValues: UserFormValues): boolean {
  return (
    formValues.email.trim().toLowerCase() !== user.email.toLowerCase() ||
    formValues.accessType !== user.accessType ||
    formValues.active !== user.active ||
    formValues.username.trim().toLowerCase() !== user.username.toLowerCase() ||
    formValues.emailVerified !== user.emailVerified
  )
}

/** The form values that survive the identity-provider sign-in; the password fields are always blank. */
function draftValues(): UserFormValues {
  return { ...values, password: '', confirmPassword: '' }
}

/** Keeps the stored draft entries that have the type of the matching form field, except the passwords. */
function pickDraft(raw: unknown): Record<string, unknown> {
  const stored: Record<string, unknown> = typeof raw === 'object' && raw !== null ? { ...raw } : {}
  const picked: Record<string, unknown> = {}
  for (const [key, base] of Object.entries(defaultValues())) {
    if (key === 'password' || key === 'confirmPassword') {
      continue
    }
    const value = stored[key]
    const fits =
      base === null ? value === null || typeof value === 'number' : typeof value === typeof base
    if (fits) {
      picked[key] = value
    }
  }
  return picked
}

/** Puts the form values back after the identity-provider sign-in. */
async function restoreDraft(raw: unknown): Promise<void> {
  const draft = pickDraft(raw)
  Object.assign(values, draft)
  // Changing the email resets the verified flag on the next tick; the stored choice wins.
  await nextTick()
  if (typeof draft.emailVerified === 'boolean') {
    values.emailVerified = draft.emailVerified
  }
}

/** Runs the save with the administrator's step-up from the second dialog. */
function onStepUpConfirm(input: StepUpInput): void {
  void submitForm(values, input)
}

const dialogTitle = computed(() =>
  isEditing.value ? t('settings.users.form.editTitle') : t('settings.users.form.addTitle'),
)

/** Seeds the form from the user being edited, or pristine defaults for "add". */
function populate(): void {
  reset()
  const user = props.user
  if (!user) {
    return
  }
  values.name = user.name
  values.username = user.username
  values.email = user.email
  values.accessType = user.accessType
  values.active = user.active
  values.emailVerified = user.emailVerified
  values.preferredLanguage = user.preferredLanguage
  values.gender = user.gender
  values.units = user.units
  values.weightUnits = user.weightUnits ?? 'default'
  values.currency = user.currency
  values.firstDayOfWeek = user.firstDayOfWeek
  values.dateFormat = user.dateFormat ?? 'automatic'
  values.timeFormat = user.timeFormat ?? 'automatic'
  values.city = user.city ?? ''
  values.birthdate = user.birthdate ?? ''
  values.heightCm = user.height
  if (user.height !== null) {
    const { feet, inches } = cmToFeetInches(user.height)
    values.heightFeet = feet
    values.heightInches = inches
  }
  markPristine()
}

// The form and the step-up come back once the identity-provider sign-in returns for this user.
let restoredDraft: unknown = null
let restoredCreate = false
useResumeOnce(
  () => props.resume,
  'admin_user_edit',
  (pending) => pending.userId === props.user?.id,
  (resume) => {
    restoredDraft = resume.pending.draft ?? {}
    idpReauth.value = resume.reauth
    open.value = true
  },
)
// A creation has no user yet, so its context carries a marker instead of an id. The passwords were not
// kept, so the step-up dialog opens when the administrator retypes them and saves again.
useResumeOnce(
  () => props.resume,
  'admin_user_create',
  (pending) => props.user === null && pending.create === true,
  (resume) => {
    restoredDraft = resume.pending.draft ?? {}
    idpReauth.value = resume.reauth
    restoredCreate = true
    open.value = true
  },
)

// Re-seed each time the dialog opens; the parent sets `user` before opening.
watch(
  open,
  (isOpen) => {
    if (!isOpen) {
      return
    }
    populate()
    if (restoredDraft !== null) {
      const draft = restoredDraft
      restoredDraft = null
      const reopenStepUp = !restoredCreate
      restoredCreate = false
      void restoreDraft(draft).then(() => {
        isStepUpOpen.value = reopenStepUp
      })
    }
  },
  { immediate: true },
)
</script>

<template>
  <FormDialog
    v-model:open="open"
    :title="dialogTitle"
    :description="t('settings.users.form.description')"
    :submit-label="isEditing ? t('settings.users.form.save') : t('settings.users.form.create')"
    :cancel-label="t('settings.users.form.cancel')"
    :close-label="t('settings.users.form.close')"
    :submitting="isSubmitting"
    :can-submit="isValid && passwordsMatch"
    content-class="max-w-2xl"
    @submit="handleSubmit"
  >
    <div class="grid grid-cols-1 gap-1 sm:grid-cols-2">
      <FormField
        class="sm:col-span-2"
        :label="t('settings.users.form.name')"
        :placeholder="t('settings.users.form.name')"
        :error="errors.name"
        required
      >
        <template #default="{ fieldId, describedBy, invalid, placeholder }">
          <Input
            :id="fieldId"
            v-model="values.name"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            name="name"
            :placeholder="placeholder"
            maxlength="250"
            :disabled="isSubmitting"
            @blur="handleBlur('name')"
          />
        </template>
      </FormField>

      <FormField
        :label="t('settings.users.form.username')"
        :error="errors.username"
        :placeholder="t('settings.users.form.username')"
        required
      >
        <template #default="{ fieldId, describedBy, invalid, placeholder }">
          <Input
            :id="fieldId"
            v-model="values.username"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            name="username"
            :placeholder="placeholder"
            maxlength="250"
            autocapitalize="none"
            :disabled="isSubmitting"
            @blur="handleBlur('username')"
          />
        </template>
      </FormField>

      <FormField
        :label="t('settings.users.form.email')"
        :error="errors.email"
        :placeholder="t('settings.users.form.email')"
        required
      >
        <template #default="{ fieldId, describedBy, invalid, placeholder }">
          <Input
            :id="fieldId"
            v-model="values.email"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            type="email"
            name="email"
            :placeholder="placeholder"
            :disabled="isSubmitting || isSelf"
            @blur="handleBlur('email')"
          />
          <p v-if="isSelf" class="text-hint">
            {{ t('settings.profile.emailManagedIn') }}
            <RouterLink :to="{ name: 'settings-security' }" class="underline" @click="open = false">
              {{ t('settings.profile.securitySettingsLink') }}
            </RouterLink>
          </p>
          <p v-else-if="emailChanged" class="text-hint">
            {{ t('settings.users.form.emailChangeHint') }}
          </p>
        </template>
      </FormField>

      <FormField
        v-if="!isEditing && mailConfigured"
        class="sm:col-span-2"
        :label="t('settings.users.form.passwordMode')"
        :hint="
          invitationAvailable
            ? t('settings.users.form.passwordModeHint')
            : t('settings.users.form.invitationNeedsActive')
        "
      >
        <template #default="{ fieldId }">
          <Select
            :id="fieldId"
            v-model="values.passwordMode"
            name="passwordMode"
            :disabled="isSubmitting || !invitationAvailable"
          >
            <option value="invitation">
              {{ t('settings.users.form.passwordModeInvitation') }}
            </option>
            <option value="password">{{ t('settings.users.form.passwordModePassword') }}</option>
          </Select>
        </template>
      </FormField>

      <FormField
        v-if="asksForPassword"
        class="sm:col-span-2"
        :label="t('settings.users.form.password')"
        :error="errors.password"
        :placeholder="t('settings.users.form.password')"
        :hint="passwordHint"
        required
      >
        <template #default="{ fieldId, describedBy, invalid, placeholder }">
          <PasswordInput
            :id="fieldId"
            v-model="values.password"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            name="new-password"
            autocomplete="new-password"
            :placeholder="placeholder"
            :disabled="isSubmitting"
            @blur="handleBlur('password')"
          />
          <PasswordStrengthMeter
            :password="values.password"
            :user-inputs="[values.name, values.username, values.email]"
          />
        </template>
      </FormField>

      <FormField
        v-if="asksForPassword"
        class="sm:col-span-2"
        :label="t('settings.users.form.confirmPassword')"
        :placeholder="t('settings.users.form.confirmPassword')"
        :error="confirmPasswordError"
        :hint="t('settings.users.form.mustChangePasswordHint')"
        required
      >
        <template #default="{ fieldId, describedBy, invalid, placeholder }">
          <PasswordInput
            :id="fieldId"
            v-model="values.confirmPassword"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            name="confirm-password"
            autocomplete="new-password"
            :placeholder="placeholder"
            :disabled="isSubmitting"
          />
        </template>
      </FormField>

      <FormField
        :label="t('settings.users.form.city')"
        :error="errors.city"
        :placeholder="t('settings.users.form.city')"
      >
        <template #default="{ fieldId, placeholder }">
          <Input
            :id="fieldId"
            v-model="values.city"
            :placeholder="placeholder"
            name="city"
            type="text"
            maxlength="45"
            autocomplete="address-level2"
            :disabled="isSubmitting"
          />
        </template>
      </FormField>

      <FormField :label="t('settings.users.form.birthdate')" :error="errors.birthdate">
        <template #default="{ fieldId }">
          <input
            :id="fieldId"
            v-model="values.birthdate"
            :class="inputFieldClass"
            name="birthdate"
            type="date"
            :disabled="isSubmitting"
          />
        </template>
      </FormField>

      <FormField :label="t('settings.users.form.gender')">
        <template #default="{ fieldId }">
          <Select :id="fieldId" v-model="values.gender" :disabled="isSubmitting">
            <option v-for="value in GENDER_OPTIONS" :key="value" :value="value">
              {{ t(`settings.users.form.genders.${value}`) }}
            </option>
          </Select>
        </template>
      </FormField>

      <FormField :label="t('settings.users.form.preferredLanguage')">
        <template #default="{ fieldId }">
          <Select :id="fieldId" v-model="values.preferredLanguage" :disabled="isSubmitting">
            <option v-for="code in languageCodes" :key="code" :value="code">
              {{ t(`settings.users.form.languages.${code}`) }}
            </option>
          </Select>
        </template>
      </FormField>

      <FormField :label="t('settings.users.form.units')">
        <template #default="{ fieldId }">
          <Select :id="fieldId" v-model="values.units" :disabled="isSubmitting">
            <option value="metric">{{ t('settings.users.form.unitsMetric') }}</option>
            <option value="imperial">{{ t('settings.users.form.unitsImperial') }}</option>
          </Select>
        </template>
      </FormField>

      <FormField :label="t('settings.users.form.weightUnits')">
        <template #default="{ fieldId }">
          <Select :id="fieldId" v-model="values.weightUnits" :disabled="isSubmitting">
            <option value="default">{{ t('settings.users.form.weightUnitsDefault') }}</option>
            <option value="metric">{{ t('settings.users.form.weightUnitsMetric') }}</option>
            <option value="imperial">{{ t('settings.users.form.weightUnitsImperial') }}</option>
          </Select>
        </template>
      </FormField>

      <FormField
        v-if="isMetric"
        :label="`${t('settings.users.form.height')} (${t('units.cm')})`"
        :error="errors.heightCm"
        :placeholder="`${t('settings.users.form.height')} (${t('units.cm')})`"
      >
        <template #default="{ fieldId, placeholder }">
          <input
            :id="fieldId"
            v-model.number="values.heightCm"
            :class="inputFieldClass"
            name="heightCm"
            type="number"
            min="50"
            max="272"
            step="1"
            :disabled="isSubmitting"
            @blur="handleBlur('heightCm')"
            :placeholder="placeholder"
          />
        </template>
      </FormField>

      <div v-else class="flex flex-col gap-1.5">
        <span class="text-meta font-medium text-foreground">{{
          t('settings.users.form.height')
        }}</span>
        <div class="flex gap-3">
          <FormField class="flex-1" :error="errors.heightFeet" :placeholder="t('units.ft')">
            <template #default="{ fieldId, describedBy, invalid, placeholder }">
              <input
                :id="fieldId"
                v-model.number="values.heightFeet"
                :class="inputFieldClass"
                :aria-describedby="describedBy"
                :aria-invalid="invalid"
                :aria-label="`${t('settings.users.form.height')} (${t('units.ft')})`"
                name="heightFeet"
                type="number"
                min="0"
                max="10"
                step="1"
                :placeholder="placeholder"
                :disabled="isSubmitting"
                @blur="handleBlur('heightFeet')"
              />
            </template>
          </FormField>
          <FormField class="flex-1" :error="errors.heightInches" :placeholder="t('units.in')">
            <template #default="{ fieldId, describedBy, invalid, placeholder }">
              <input
                :id="fieldId"
                v-model.number="values.heightInches"
                :class="inputFieldClass"
                :aria-describedby="describedBy"
                :aria-invalid="invalid"
                :aria-label="`${t('settings.users.form.height')} (${t('units.in')})`"
                name="heightInches"
                type="number"
                min="0"
                max="11"
                step="1"
                :placeholder="placeholder"
                :disabled="isSubmitting"
                @blur="handleBlur('heightInches')"
              />
            </template>
          </FormField>
        </div>
      </div>

      <FormField :label="t('settings.users.form.currency')">
        <template #default="{ fieldId }">
          <Select :id="fieldId" v-model="values.currency" :disabled="isSubmitting">
            <option v-for="value in CURRENCY_OPTIONS" :key="value" :value="value">
              {{ t(`settings.users.form.currencies.${value}`) }}
            </option>
          </Select>
        </template>
      </FormField>

      <FormField :label="t('settings.users.form.firstDayOfWeek')">
        <template #default="{ fieldId }">
          <Select :id="fieldId" v-model="values.firstDayOfWeek" :disabled="isSubmitting">
            <option v-for="value in WEEKDAY_OPTIONS" :key="value" :value="value">
              {{ t(`settings.users.form.weekdays.${value}`) }}
            </option>
          </Select>
        </template>
      </FormField>

      <FormField :label="t('settings.users.form.dateFormat')">
        <template #default="{ fieldId }">
          <Select :id="fieldId" v-model="values.dateFormat" :disabled="isSubmitting">
            <option value="automatic">{{ t('settings.users.form.formatAutomatic') }}</option>
            <option v-for="value in DATE_FORMAT_OPTIONS" :key="value" :value="value">
              {{ dateFormatExample(value, locale) }}
            </option>
          </Select>
        </template>
      </FormField>

      <FormField :label="t('settings.users.form.timeFormat')">
        <template #default="{ fieldId }">
          <Select :id="fieldId" v-model="values.timeFormat" :disabled="isSubmitting">
            <option value="automatic">{{ t('settings.users.form.formatAutomatic') }}</option>
            <option v-for="value in TIME_FORMAT_OPTIONS" :key="value" :value="value">
              {{ timeFormatExample(value, locale) }}
            </option>
          </Select>
        </template>
      </FormField>

      <FormField :label="t('settings.users.form.accessType')">
        <template #default="{ fieldId }">
          <Select :id="fieldId" v-model="values.accessType" :disabled="isSubmitting">
            <option value="regular">{{ t('settings.users.form.accessTypeRegular') }}</option>
            <option value="admin">{{ t('settings.users.form.accessTypeAdmin') }}</option>
          </Select>
        </template>
      </FormField>

      <fieldset class="flex flex-col gap-3 sm:col-span-2">
        <legend class="mb-1 text-meta font-medium text-foreground">
          {{ t('settings.users.form.statusLegend') }}
        </legend>
        <Switch v-model="values.active" :disabled="isSubmitting">
          {{ t('settings.users.form.active') }}
        </Switch>
        <template v-if="emailChanged && user">
          <!-- The stored address keeps its status until the new one applies. -->
          <Switch :model-value="user.emailVerified" disabled>
            {{ t('settings.users.form.emailVerified') }}
          </Switch>
          <p class="text-hint">{{ t('settings.users.form.emailVerifiedCurrentHint') }}</p>
          <Switch v-model="values.emailVerified" :disabled="isSubmitting">
            {{ t('settings.users.form.newEmailVerified') }}
          </Switch>
        </template>
        <Switch v-else v-model="values.emailVerified" :disabled="isSubmitting">
          {{ t('settings.users.form.emailVerified') }}
        </Switch>
      </fieldset>

      <p class="text-hint sm:col-span-2">* {{ t('settings.users.form.requiredField') }}</p>
    </div>
  </FormDialog>
  <StepUpDialog
    v-model:open="isStepUpOpen"
    v-model:reauth="idpReauth"
    :action="user ? 'admin_user_edit' : 'admin_user_create'"
    :title="t('settings.users.form.stepUpTitle')"
    :description="
      user
        ? t('settings.users.form.stepUpDescription', { username: user.username })
        : t('settings.users.form.stepUpCreateDescription')
    "
    :confirm-label="user ? t('settings.users.form.stepUpConfirm') : t('settings.users.form.create')"
    :require-password="requirePassword"
    :require-mfa="requireMfa"
    :pending-context="
      user ? { userId: user.id, draft: draftValues() } : { create: true, draft: draftValues() }
    "
    :pending="updateMutation.isPending.value || createMutation.isPending.value"
    @confirm="onStepUpConfirm"
  />
</template>
