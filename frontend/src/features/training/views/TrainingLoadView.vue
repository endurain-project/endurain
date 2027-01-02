<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'

import TrainingLoadPanel from '@/features/training/components/TrainingLoadPanel.vue'
import TrainingLoadSettingsCard from '@/features/training/components/TrainingLoadSettingsCard.vue'
import { PageHeader } from '@/components/ui/page-header'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { LOAD_RANGES, type LoadRangeKey } from '@/features/training/utils/loadRange'

/**
 * Training load zone. Shows the fitness, fatigue and form of a chosen window ending today, the
 * last 7 days and the 4-week trend, the daily load, and the setting that picks how each sport is measured.
 */
const { t } = useI18n()

const rangeKey = ref<LoadRangeKey>('months3')

/**
 * Switches the load window.
 *
 * @param value - The tab value the switcher emitted.
 */
function selectRange(value: string | number): void {
  rangeKey.value = value as LoadRangeKey
}
</script>

<template>
  <div class="flex flex-col gap-3">
    <PageHeader :title="t('training.load.title')" :description="t('training.load.subtitle')" />

    <Tabs
      class="self-end"
      :model-value="rangeKey"
      data-testid="load-range"
      @update:model-value="selectRange"
    >
      <TabsList :aria-label="t('training.load.rangeLabel')">
        <TabsTrigger v-for="key in LOAD_RANGES" :key="key" :value="key">
          {{ t(`training.load.range.${key}`) }}
        </TabsTrigger>
      </TabsList>
    </Tabs>

    <TrainingLoadPanel :range="rangeKey" daily recent />

    <TrainingLoadSettingsCard />
  </div>
</template>
