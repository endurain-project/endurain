<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { ActivityGearOptions } from '@/features/activities/composables/useActivityDetail'
import type { GearType } from '@/features/gears/types'

import { Button } from '@/components/ui/button'
import { FormField } from '@/components/ui/form-field'
import { Select } from '@/components/ui/select'
import { presentGearType } from '@/features/gears/utils/gearType'

const props = defineProps<{
  /** The gear types the activity takes, one gear of each at most. */
  gearTypes: readonly GearType[]
  /** The gears to pick from, per gear type, and whether they have loaded. */
  options: ActivityGearOptions
  /** Whether the controls are disabled. */
  disabled?: boolean
}>()

/** The gear picked for each gear type, or `null` for none. */
const selected = defineModel<Partial<Record<GearType, string | null>>>({ required: true })

const { t } = useI18n()

const hasOptions = computed(() =>
  props.gearTypes.some((type) => (props.options.gearsByType[type] ?? []).length > 0),
)
</script>

<template>
  <p v-if="options.isPending" class="text-hint">{{ t('activities.gear.loading') }}</p>
  <div v-else-if="options.isError" class="flex flex-col items-start gap-2">
    <p class="text-hint">{{ t('activities.gear.optionsError') }}</p>
    <Button type="button" variant="outline" size="sm" @click="options.refetch()">
      {{ t('activities.gear.retry') }}
    </Button>
  </div>
  <template v-else>
    <FormField v-for="type in gearTypes" :key="type" :label="t(presentGearType(type).labelKey)">
      <template #default="{ fieldId }">
        <Select
          :id="fieldId"
          :model-value="selected[type] ?? null"
          :disabled="disabled"
          @update:model-value="(gearId: string | null) => (selected[type] = gearId)"
        >
          <option :value="null">{{ t('activities.gear.notSet') }}</option>
          <option v-for="gear in options.gearsByType[type] ?? []" :key="gear.id" :value="gear.id">
            {{ gear.nickname }}
          </option>
        </Select>
      </template>
    </FormField>
    <p v-if="!hasOptions" class="text-hint">{{ t('activities.gear.noGears') }}</p>
  </template>
</template>
