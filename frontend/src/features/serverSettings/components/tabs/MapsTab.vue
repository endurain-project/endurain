<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import { Alert } from '@/components/ui/alert'
import { FormField } from '@/components/ui/form-field'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { SectionCard } from '@/components/ui/section-card'
import { Select } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import {
  CUSTOM_TEMPLATE,
  useServerSettingsFormContext,
} from '@/features/serverSettings/composables/useServerSettingsForm'

const { t } = useI18n()
const {
  values,
  errors,
  isSubmitting,
  handleSubmit,
  handleBlur,
  settings,
  templates,
  isGeocodeService,
  geocodingHostPlaceholder,
  selectedTemplate,
  selectedTemplateData,
  isCustomTemplate,
  selectTemplate,
} = useServerSettingsFormContext()
</script>

<template>
  <form class="flex flex-col gap-3" novalidate @submit.prevent="handleSubmit">
    <SectionCard data-setting="section-maps" :title="t('settings.server.maps.title')">
      <FormField
        class="sm:max-w-xs"
        data-setting="maps-template"
        :label="t('settings.server.maps.template')"
      >
        <template #default="{ fieldId }">
          <Select
            :id="fieldId"
            :model-value="selectedTemplate"
            :disabled="isSubmitting"
            @update:model-value="selectTemplate"
          >
            <option
              v-for="template in templates"
              :key="template.templateId"
              :value="template.templateId"
            >
              {{ template.name }}
            </option>
            <option :value="CUSTOM_TEMPLATE">{{ t('settings.server.maps.templateCustom') }}</option>
          </Select>
        </template>
      </FormField>

      <Alert v-if="!isCustomTemplate && selectedTemplateData?.requiresApiKeyBackend" kind="warning">
        {{ t('settings.server.maps.apiKeyBackendWarning') }}
      </Alert>
      <Alert v-if="!isCustomTemplate && selectedTemplateData?.requiresApiKeyFrontend" kind="info">
        {{ t('settings.server.maps.apiKeyFrontendWarning') }}
      </Alert>

      <FormField
        data-setting="maps-url"
        :label="t('settings.server.maps.url')"
        :hint="t('settings.server.maps.urlHint')"
        :error="errors.tileserverUrl"
      >
        <template #default="{ fieldId, describedBy, invalid }">
          <Input
            :id="fieldId"
            v-model="values.tileserverUrl"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            type="text"
            inputmode="url"
            maxlength="2048"
            :disabled="isSubmitting || !isCustomTemplate"
            @blur="handleBlur('tileserverUrl')"
          />
        </template>
      </FormField>

      <FormField data-setting="maps-attribution" :label="t('settings.server.maps.attribution')">
        <template #default="{ fieldId }">
          <Input
            :id="fieldId"
            v-model="values.tileserverAttribution"
            type="text"
            maxlength="1024"
            :disabled="isSubmitting || !isCustomTemplate"
          />
        </template>
      </FormField>

      <FormField
        class="sm:max-w-xs"
        data-setting="maps-api-key"
        :label="t('settings.server.maps.apiKey')"
        :hint="t('settings.server.maps.apiKeyWarning')"
        :error="errors.tileserverApiKey"
      >
        <template #default="{ fieldId, describedBy, invalid }">
          <Input
            :id="fieldId"
            v-model="values.tileserverApiKey"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            type="password"
            maxlength="256"
            autocomplete="off"
            :placeholder="
              settings.tileserverApiKeySet ? t('settings.server.maps.apiKeyStored') : ''
            "
            :disabled="isSubmitting || values.removeTileserverApiKey"
            @blur="handleBlur('tileserverApiKey')"
          />
        </template>
      </FormField>
      <Switch
        v-if="settings.tileserverApiKeySet"
        v-model="values.removeTileserverApiKey"
        :disabled="isSubmitting"
      >
        {{ t('settings.server.maps.apiKeyRemove') }}
      </Switch>

      <div class="flex flex-col gap-1" data-setting="maps-background-color">
        <Label for="server-map-bg-color">{{ t('settings.server.maps.backgroundColor') }}</Label>
        <div class="flex items-center gap-3">
          <input
            id="server-map-bg-color"
            v-model="values.mapBackgroundColor"
            type="color"
            class="h-11 w-16 lg:h-9 cursor-pointer rounded-input border border-input bg-background p-1 disabled:cursor-not-allowed disabled:opacity-60"
            :disabled="isSubmitting || !isCustomTemplate"
          />
          <span class="text-body tabular-nums">{{ values.mapBackgroundColor }}</span>
        </div>
      </div>

      <Switch
        v-model="values.tileserverRegenerateThumbnailsOnChange"
        data-setting="maps-regenerate-thumbnails"
        :disabled="isSubmitting"
      >
        {{ t('settings.server.maps.regenerateThumbnails') }}
      </Switch>
    </SectionCard>

    <SectionCard
      data-setting="section-geocoding"
      :title="t('settings.server.geocoding.title')"
      :description="t('settings.server.geocoding.description')"
    >
      <FormField
        class="sm:max-w-xs"
        data-setting="geocoding-service"
        :label="t('settings.server.geocoding.service')"
      >
        <template #default="{ fieldId, describedBy }">
          <Select
            :id="fieldId"
            v-model="values.geocodingService"
            :aria-describedby="describedBy"
            :disabled="isSubmitting"
          >
            <option value="nominatim">{{ t('settings.server.geocoding.serviceNominatim') }}</option>
            <option value="photon">{{ t('settings.server.geocoding.servicePhoton') }}</option>
            <option value="geocode">{{ t('settings.server.geocoding.serviceGeocode') }}</option>
          </Select>
        </template>
      </FormField>

      <template v-if="!isGeocodeService">
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <FormField
            data-setting="geocoding-host"
            :label="t('settings.server.geocoding.host')"
            :hint="t('settings.server.geocoding.hostHint')"
          >
            <template #default="{ fieldId, describedBy }">
              <Input
                :id="fieldId"
                v-model="values.geocodingHost"
                :aria-describedby="describedBy"
                type="text"
                maxlength="253"
                autocomplete="off"
                :placeholder="geocodingHostPlaceholder"
                :disabled="isSubmitting"
              />
            </template>
          </FormField>

          <FormField
            data-setting="geocoding-path"
            :label="t('settings.server.geocoding.path')"
            :hint="t('settings.server.geocoding.pathHint')"
            :error="errors.geocodingPath"
          >
            <template #default="{ fieldId, describedBy, invalid }">
              <Input
                :id="fieldId"
                v-model="values.geocodingPath"
                :aria-describedby="describedBy"
                :aria-invalid="invalid"
                type="text"
                maxlength="255"
                autocomplete="off"
                :disabled="isSubmitting"
                @blur="handleBlur('geocodingPath')"
              />
            </template>
          </FormField>
        </div>

        <Switch
          v-model="values.geocodingUseHttps"
          data-setting="geocoding-use-https"
          :disabled="isSubmitting"
        >
          {{ t('settings.server.geocoding.useHttps') }}
        </Switch>
      </template>

      <FormField
        class="sm:max-w-xs"
        data-setting="geocoding-rate-limit"
        :label="t('settings.server.geocoding.rateLimit')"
        :hint="t('settings.server.geocoding.rateLimitHint')"
        :error="errors.geocodingRateLimit"
      >
        <template #default="{ fieldId, describedBy, invalid }">
          <Input
            :id="fieldId"
            v-model="values.geocodingRateLimit"
            :aria-describedby="describedBy"
            :aria-invalid="invalid"
            type="text"
            inputmode="decimal"
            maxlength="6"
            :disabled="isSubmitting"
            @blur="handleBlur('geocodingRateLimit')"
          />
        </template>
      </FormField>

      <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <FormField
          data-setting="geocoding-api-key"
          :label="t('settings.server.geocoding.apiKey')"
          :error="errors.geocodingApiKey"
        >
          <template #default="{ fieldId, describedBy, invalid }">
            <Input
              :id="fieldId"
              v-model="values.geocodingApiKey"
              :aria-describedby="describedBy"
              :aria-invalid="invalid"
              type="password"
              maxlength="256"
              autocomplete="off"
              :placeholder="
                settings.geocodingApiKeySet ? t('settings.server.geocoding.apiKeyStored') : ''
              "
              :disabled="isSubmitting || values.removeGeocodingApiKey"
              @blur="handleBlur('geocodingApiKey')"
            />
          </template>
        </FormField>

        <FormField
          v-if="!isGeocodeService"
          data-setting="geocoding-api-key-header"
          :label="t('settings.server.geocoding.apiKeyHeader')"
          :hint="t('settings.server.geocoding.apiKeyHeaderHint')"
          :error="errors.geocodingApiKeyHeader"
        >
          <template #default="{ fieldId, describedBy, invalid }">
            <Input
              :id="fieldId"
              v-model="values.geocodingApiKeyHeader"
              :aria-describedby="describedBy"
              :aria-invalid="invalid"
              type="text"
              maxlength="100"
              autocomplete="off"
              :disabled="isSubmitting"
              @blur="handleBlur('geocodingApiKeyHeader')"
            />
          </template>
        </FormField>
      </div>
      <Switch
        v-if="settings.geocodingApiKeySet"
        v-model="values.removeGeocodingApiKey"
        :disabled="isSubmitting"
      >
        {{ t('settings.server.geocoding.apiKeyRemove') }}
      </Switch>
    </SectionCard>
  </form>
</template>
