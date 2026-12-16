<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'

import { useGearQuery } from '@/features/gears/composables/useGears'
import { presentGearType } from '@/features/gears/utils/gearType'

const props = defineProps<{
  /** The gear the activity carries. */
  gearId: string
}>()

const { t } = useI18n()

const { data: gear } = useGearQuery(() => props.gearId)
const icon = computed(() => (gear.value ? presentGearType(gear.value.gearType).icon : null))
</script>

<template>
  <RouterLink
    :to="{ name: 'gear', params: { id: gearId } }"
    class="inline-flex items-center gap-2 self-start text-body text-brand hover:underline"
  >
    <component :is="icon" v-if="icon" class="size-4" aria-hidden="true" />
    {{ gear?.nickname ?? t('activities.gear.loading') }}
  </RouterLink>
</template>
