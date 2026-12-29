<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import type { HealthDataSource } from '@/features/health/types'

import HealthSourceKeyDialog from '@/features/health/components/HealthSourceKeyDialog.vue'
import HealthSourceLabel from '@/features/health/components/HealthSourceLabel.vue'
import HealthSourcePriorityCard from '@/features/health/components/HealthSourcePriorityCard.vue'
import HealthSourceRenameDialog from '@/features/health/components/HealthSourceRenameDialog.vue'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ErrorState } from '@/components/ui/error-state'
import { Skeleton } from '@/components/ui/skeleton'
import { useToasts } from '@/composables/useToasts'
import { useDataSourceLabels } from '@/features/health/composables/useDataSourceLabels'
import { useSourcePrioritiesQuery } from '@/features/health/composables/useHealth'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'

const { t } = useI18n()
const { formatDate } = useDateTimeFormat()
const toasts = useToasts()
const { sourcesQuery, apiKeysQuery, keyPrefix, sourceLabel } = useDataSourceLabels()
const prioritiesQuery = useSourcePrioritiesQuery()

const queries = [sourcesQuery, apiKeysQuery, prioritiesQuery]
const isError = computed(() => queries.some((query) => query.isError.value))
const isPending = computed(() => queries.some((query) => query.isPending.value))

const sources = computed(() => sourcesQuery.data.value ?? [])
const priorities = computed(() => prioritiesQuery.data.value ?? [])

/** Reads again whatever failed to load. */
function retry(): void {
  for (const query of queries) {
    if (query.isError.value) {
      void query.refetch()
    }
  }
}

/** The client source the open dialog changes; kept while the dialog closes. */
const editedSource = ref<HealthDataSource | null>(null)
const isRenameOpen = ref(false)
const isKeyOpen = ref(false)

function openRename(source: HealthDataSource): void {
  editedSource.value = source
  isRenameOpen.value = true
}

function openKey(source: HealthDataSource): void {
  editedSource.value = source
  isKeyOpen.value = true
}
</script>

<template>
  <section class="flex flex-col gap-3">
    <header class="flex flex-col gap-1">
      <h1 class="text-page-title">{{ t('health.sources.title') }}</h1>
      <p class="text-body">{{ t('health.sources.subtitle') }}</p>
    </header>

    <Card v-if="isError">
      <ErrorState
        :title="t('health.sources.error.title')"
        :description="t('health.sources.error.description')"
        @retry="retry"
      >
        <template #action="{ retry: onRetry }">
          <Button variant="outline" @click="onRetry">{{ t('health.sources.error.retry') }}</Button>
        </template>
      </ErrorState>
    </Card>

    <div v-else-if="isPending" class="flex flex-col gap-3" aria-busy="true">
      <Skeleton class="h-40 rounded-card" />
      <Skeleton class="h-40 rounded-card" />
    </div>

    <template v-else>
      <Card as="section" class="flex flex-col gap-3" :aria-label="t('health.sources.listTitle')">
        <h2 class="text-card-heading">{{ t('health.sources.listTitle') }}</h2>
        <ul class="divide-y divide-border">
          <li
            v-for="source in sources"
            :key="source.id"
            class="flex flex-wrap items-center justify-between gap-3 py-2"
          >
            <div class="min-w-0">
              <p :id="`health-source-${source.id}`" class="text-item-title">
                <HealthSourceLabel :provider="source.provider" :label="sourceLabel(source)" />
              </p>
              <p class="text-hint">
                {{ t('health.sources.added', { date: formatDate(source.createdAt) }) }}
              </p>
              <p v-if="source.appId !== null" class="text-hint break-words">{{ source.appId }}</p>
              <p v-else-if="source.kind === 'client'" class="text-hint">
                {{
                  keyPrefix(source) === null
                    ? t('health.sources.noKey')
                    : t('health.sources.label.apiKey', { prefix: keyPrefix(source) })
                }}
              </p>
            </div>
            <div v-if="source.kind === 'client'" class="flex shrink-0 items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                :aria-describedby="`health-source-${source.id}`"
                @click="openRename(source)"
              >
                {{ t('health.sources.rename.button') }}
              </Button>
              <Button
                v-if="source.appId === null"
                variant="outline"
                size="sm"
                :aria-describedby="`health-source-${source.id}`"
                @click="openKey(source)"
              >
                {{ t('health.sources.changeKey.button') }}
              </Button>
            </div>
          </li>
        </ul>
      </Card>

      <section class="flex flex-col gap-3" aria-labelledby="health-source-order">
        <header class="flex flex-col gap-1">
          <h2 id="health-source-order" class="text-section-heading">
            {{ t('health.sources.priority.title') }}
          </h2>
          <p class="text-hint">{{ t('health.sources.priority.explanation') }}</p>
        </header>
        <div class="grid grid-cols-1 gap-3 lg:grid-cols-2">
          <HealthSourcePriorityCard
            v-for="priority in priorities"
            :key="priority.metric"
            :title="t(`health.${priority.metric}.title`)"
            :priority="priority"
            :sources="sources"
            :source-label="sourceLabel"
          />
        </div>
      </section>
    </template>

    <template v-if="editedSource">
      <HealthSourceRenameDialog
        v-model:open="isRenameOpen"
        :source="editedSource"
        @success="(message) => toasts.success(message)"
        @error="(message) => toasts.error(message)"
      />
      <HealthSourceKeyDialog
        v-model:open="isKeyOpen"
        :source="editedSource"
        :api-keys="apiKeysQuery.data.value ?? []"
        @success="(message) => toasts.success(message)"
        @error="(message) => toasts.error(message)"
      />
    </template>
  </section>
</template>
