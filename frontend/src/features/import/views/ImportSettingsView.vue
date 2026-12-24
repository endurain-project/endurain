<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import BulkImportCard from '@/features/import/components/BulkImportCard.vue'
import BulkImportHistory from '@/features/import/components/BulkImportHistory.vue'
import StravaImportCard from '@/features/import/components/StravaImportCard.vue'

const { t } = useI18n()
</script>

<template>
  <div class="flex flex-col gap-3">
    <div class="flex flex-col gap-1">
      <h1 class="text-page-title">{{ t('settings.import.title') }}</h1>
      <p class="text-body">{{ t('settings.import.subtitle') }}</p>
    </div>

    <StravaImportCard />
    <BulkImportCard source="garmin" />
    <BulkImportCard source="generic" />
    <BulkImportHistory />
  </div>
</template>
