<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { ActivityType } from '../types'
import { groupActivityTypes } from '../utils/activityCategories'
import { presentActivityType, sortActivityTypesByLabel } from '../utils/activityType'

/**
 * The options of an activity type `Select`, in a labelled section per discipline and sorted by
 * label within each.
 */
const props = defineProps<{
  /** The activity types to pick from. */
  types: readonly ActivityType[]
}>()

const { t, locale } = useI18n()

const sections = computed(() =>
  groupActivityTypes(sortActivityTypesByLabel(props.types, t, locale.value)),
)
</script>

<template>
  <optgroup v-for="section in sections" :key="section.labelKey" :label="t(section.labelKey)">
    <option v-for="type in section.types" :key="type" :value="type">
      {{ t(presentActivityType(type).labelKey) }}
    </option>
  </optgroup>
</template>
