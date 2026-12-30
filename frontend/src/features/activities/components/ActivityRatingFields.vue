<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import { FormField } from '@/components/ui/form-field'
import { Select } from '@/components/ui/select'
import { FEELING_LEVELS, RPE_LEVELS } from '@/features/activities/utils/ratings'

defineProps<{
  disabled?: boolean
}>()

/** The stored perceived exertion of the level picked; `null` for none. */
const rpe = defineModel<number | null>('rpe', { required: true })
/** The stored feeling of the level picked; `null` for none. */
const feeling = defineModel<number | null>('feeling', { required: true })

const { t } = useI18n()
</script>

<template>
  <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
    <FormField :label="t('activities.ratings.rpe')">
      <template #default="{ fieldId }">
        <Select :id="fieldId" v-model="rpe" class="w-full" :disabled="disabled">
          <option :value="null">{{ t('activities.ratings.notSet') }}</option>
          <option v-for="option in RPE_LEVELS" :key="option.value" :value="option.value">
            {{
              t('activities.ratings.rpeOption', { level: option.level, label: t(option.labelKey) })
            }}
          </option>
        </Select>
      </template>
    </FormField>

    <FormField :label="t('activities.ratings.feeling')">
      <template #default="{ fieldId }">
        <Select :id="fieldId" v-model="feeling" class="w-full" :disabled="disabled">
          <option :value="null">{{ t('activities.ratings.notSet') }}</option>
          <option v-for="option in FEELING_LEVELS" :key="option.value" :value="option.value">
            {{ t(option.labelKey) }}
          </option>
        </Select>
      </template>
    </FormField>
  </div>
</template>
