<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import BulkImportCard from '@/features/import/components/BulkImportCard.vue'
import BulkImportHistory from '@/features/import/components/BulkImportHistory.vue'
import StravaImportCard from '@/features/import/components/StravaImportCard.vue'
import { PageHeader } from '@/components/ui/page-header'

const { t } = useI18n()
</script>

<template>
  <div class="flex flex-col gap-3">
    <PageHeader :title="t('settings.import.title')" :description="t('settings.import.subtitle')" />

    <StravaImportCard />
    <BulkImportCard source="garmin" />
    <BulkImportCard source="generic" />
    <BulkImportHistory />
  </div>
</template>
