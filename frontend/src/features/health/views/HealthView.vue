<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { RouterView } from 'vue-router'

import SectionNav from '@/components/SectionNav.vue'
import { HEALTH_ZONES } from '@/features/health/healthNav'

/**
 * Health shell. Renders the page heading and a two-column layout — the zone
 * sidebar beside the active zone (a nested child route) — mirroring the
 * settings shell. Below `lg` the sidebar collapses to the top of the flow.
 */
const { t } = useI18n()
</script>

<template>
  <section class="flex flex-col gap-3">
    <div class="grid gap-3 lg:grid-cols-[16rem_minmax(0,1fr)] lg:items-start">
      <aside class="flex flex-col gap-3 lg:sticky lg:top-6">
        <header class="flex flex-col gap-1">
          <h1 class="text-page-title">{{ t('health.title') }}</h1>
          <p class="text-body">{{ t('health.subtitle') }}</p>
        </header>

        <SectionNav :zones="HEALTH_ZONES" :label="t('health.nav.label')" />
      </aside>

      <RouterView />
    </div>
  </section>
</template>
