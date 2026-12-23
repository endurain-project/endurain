<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import { Alert } from '@/components/ui/alert'
import { Card } from '@/components/ui/card'
import { FormField } from '@/components/ui/form-field'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import LoginPhotoCard from '@/features/serverSettings/components/LoginPhotoCard.vue'
import { useServerSettingsFormContext } from '@/features/serverSettings/composables/useServerSettingsForm'

const emit = defineEmits<{
  /** The login photo was replaced or removed. */
  photoChanged: []
}>()

const { t } = useI18n()
const { values, errors, isSubmitting, handleSubmit, handleBlur, settings } =
  useServerSettingsFormContext()

/** How long original activity files are kept, in the order the choices are offered. */
const ACTIVITY_FILE_RETENTION_OPTIONS = ['forever', 'days', 'none'] as const

/** Records-per-page options offered in the list. */
const NUM_RECORDS_OPTIONS = [5, 10, 25, 50, 100] as const
</script>

<template>
  <form class="flex flex-col gap-3" novalidate @submit.prevent="handleSubmit">
    <Card class="flex flex-col gap-3" data-setting="section-general">
      <h2 class="text-card-heading">{{ t('settings.server.general.title') }}</h2>
      <div class="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <FormField data-setting="general-units" :label="t('settings.server.general.units')">
          <template #default="{ fieldId }">
            <Select :id="fieldId" v-model="values.units" :disabled="isSubmitting">
              <option value="metric">{{ t('settings.server.general.unitsMetric') }}</option>
              <option value="imperial">{{ t('settings.server.general.unitsImperial') }}</option>
            </Select>
          </template>
        </FormField>

        <FormField data-setting="general-currency" :label="t('settings.server.general.currency')">
          <template #default="{ fieldId }">
            <Select :id="fieldId" v-model="values.currency" :disabled="isSubmitting">
              <option value="euro">{{ t('settings.server.general.currencyEuro') }}</option>
              <option value="dollar">{{ t('settings.server.general.currencyDollar') }}</option>
              <option value="pound">{{ t('settings.server.general.currencyPound') }}</option>
            </Select>
          </template>
        </FormField>

        <FormField
          data-setting="general-num-records"
          :label="t('settings.server.general.numRecords')"
        >
          <template #default="{ fieldId }">
            <Select :id="fieldId" v-model="values.numRecordsPerPage" :disabled="isSubmitting">
              <option v-for="size in NUM_RECORDS_OPTIONS" :key="size" :value="size">
                {{ size }}
              </option>
            </Select>
          </template>
        </FormField>
      </div>
    </Card>

    <Card class="flex flex-col gap-3" data-setting="section-retention">
      <h2 class="text-card-heading">{{ t('settings.server.retention.title') }}</h2>
      <FormField
        data-setting="retention-read-notifications"
        :label="t('settings.server.retention.readNotifications')"
        :hint="t('settings.server.retention.readNotificationsHint')"
        :error="errors.readNotificationRetentionDays"
      >
        <template #default="{ fieldId, describedBy, invalid }">
          <Input
            :id="fieldId"
            v-model="values.readNotificationRetentionDays"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            type="text"
            inputmode="numeric"
            maxlength="4"
            :disabled="isSubmitting"
            @blur="handleBlur('readNotificationRetentionDays')"
          />
        </template>
      </FormField>

      <FormField
        data-setting="retention-activity-files"
        :label="t('settings.server.retention.activityFiles')"
        :hint="t('settings.server.retention.activityFilesHint')"
      >
        <template #default="{ fieldId, describedBy }">
          <Select
            :id="fieldId"
            v-model="values.activityFileRetention"
            :aria-describedby="describedBy"
            :disabled="isSubmitting"
          >
            <option v-for="option in ACTIVITY_FILE_RETENTION_OPTIONS" :key="option" :value="option">
              {{ t(`settings.server.retention.activityFilesOptions.${option}`) }}
            </option>
          </Select>
        </template>
      </FormField>

      <FormField
        data-setting="retention-activity-files-days"
        :label="t('settings.server.retention.activityFilesDays')"
        :hint="t('settings.server.retention.activityFilesDaysHint')"
        :error="errors.activityFileRetentionDays"
      >
        <template #default="{ fieldId, describedBy, invalid }">
          <Input
            :id="fieldId"
            v-model="values.activityFileRetentionDays"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            type="text"
            inputmode="numeric"
            maxlength="4"
            :disabled="isSubmitting || values.activityFileRetention !== 'days'"
            @blur="handleBlur('activityFileRetentionDays')"
          />
        </template>
      </FormField>

      <Alert v-if="values.activityFileRetention !== 'forever'" kind="warning">
        {{ t(`settings.server.retention.activityFilesWarning.${values.activityFileRetention}`) }}
      </Alert>
    </Card>

    <Card class="flex flex-col gap-3" data-setting="section-bulk-import">
      <h2 class="text-card-heading">{{ t('settings.import.bulk.title') }}</h2>
      <Switch
        v-model="values.bulkImportFolderScanEnabled"
        data-setting="bulk-import-folder-scan"
        :disabled="isSubmitting"
      >
        {{ t('settings.server.bulkImport.folderScan') }}
      </Switch>
      <Alert kind="info">{{ t('settings.server.bulkImport.folderScanHint') }}</Alert>
    </Card>

    <LoginPhotoCard
      data-setting="section-photo"
      :login-photo-set="settings.loginPhotoSet"
      @changed="emit('photoChanged')"
    />
  </form>
</template>
