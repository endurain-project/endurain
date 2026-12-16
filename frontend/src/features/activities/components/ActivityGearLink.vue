<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'

import GearTypeIcon from '@/features/gears/components/GearTypeIcon.vue'
import { useGearQuery } from '@/features/gears/composables/useGears'

const props = defineProps<{
  /** The gear the activity carries. */
  gearId: string
}>()

const { t } = useI18n()

const { data: gear } = useGearQuery(() => props.gearId)
</script>

<template>
  <RouterLink
    :to="{ name: 'gear', params: { id: gearId } }"
    class="inline-flex items-center gap-2 self-start text-body text-brand hover:underline"
  >
    <GearTypeIcon v-if="gear" :type="gear.gearType" class="size-4" />
    {{ gear?.nickname ?? t('activities.gear.loading') }}
  </RouterLink>
</template>
