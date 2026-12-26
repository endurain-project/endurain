<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute } from 'vue-router'
import { LocateFixed, User as UserIcon, Users as UsersIcon } from '@lucide/vue'

import type { MapViewport } from '@/composables/useMapProvider'
import type { ActivityType } from '@/features/activities/types'
import type { HeatmapFilters, HeatmapScope } from '@/features/heatmap/types'

import HeatmapMap from '@/features/heatmap/components/HeatmapMap.vue'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { EmptyState } from '@/components/ui/empty-state'
import { ErrorState } from '@/components/ui/error-state'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import {
  getScalarQueryString,
  parseIsoDateQuery,
  useRouteQueryReplacement,
} from '@/composables/useRouteQuery'
import { useDebouncedRef } from '@/composables/useDebouncedRef'
import { useUserActivityTypesQuery } from '@/features/activities/composables/useActivities'
import {
  ACTIVITY_TYPE_LABEL_KEYS,
  activityTypeIsVirtual,
  isActivityType,
  parseActivityTypeFilterQuery,
  presentActivityType,
  sortActivityTypesByLabel,
} from '@/features/activities/utils/activityType'
import { retryWaitMessage } from '@/services/problems'
import { useHeatmapQuery } from '@/features/heatmap/composables/useHeatmap'
import { hasUsableDates } from '@/features/heatmap/utils/filters'
import { toHeatPoints } from '@/features/heatmap/utils/weight'

const { t, locale } = useI18n()
const route = useRoute()

// Filters, read from the URL so a refresh or a shared link keeps them.
const scope = ref<HeatmapScope>(
  getScalarQueryString(route.query.scope) === 'visible' ? 'visible' : 'mine',
)
const typeFilter = ref(parseActivityTypeFilterQuery(route.query.type))
const startDate = ref(parseIsoDateQuery(route.query.startDate))
const endDate = ref(parseIsoDateQuery(route.query.endDate))

/** String proxy for the Tabs primitive, whose model is a plain `string`. */
const scopeModel = computed<string>({
  get: () => scope.value,
  set: (value) => {
    scope.value = value === 'visible' ? 'visible' : 'mine'
  },
})

/** Every type a heatmap can hold: a virtual activity never counts. */
const ALL_TYPES = Object.keys(ACTIVITY_TYPE_LABEL_KEYS)
  .filter(isActivityType)
  .filter((type) => !activityTypeIsVirtual(type))

const typesQuery = useUserActivityTypesQuery()
/** The types to pick from: the user's own, or every type when others' activities count, and the picked one. */
const typeOptions = computed(() => {
  const types = new Set<ActivityType>(
    scope.value === 'visible' ? ALL_TYPES : (typesQuery.data.value ?? []),
  )
  if (typeFilter.value) {
    types.add(typeFilter.value)
  }
  return sortActivityTypesByLabel([...types], t, locale.value)
})

/** How long the dates must stay unchanged before they are used, so a year being typed is not, in milliseconds. */
const DATES_DEBOUNCE_MS = 300

const enteredDates = computed(() => ({
  startDate: startDate.value || null,
  endDate: endDate.value || null,
}))
const settledDates = useDebouncedRef(enteredDates, enteredDates.value, DATES_DEBOUNCE_MS)
const hasInvalidDates = computed(() => !hasUsableDates(settledDates.value))
/** The last usable dates entered, which the heatmap shown is for. */
const usedDates = ref(
  hasUsableDates(enteredDates.value) ? enteredDates.value : { startDate: null, endDate: null },
)
watch(settledDates, (dates) => {
  if (hasUsableDates(dates)) {
    usedDates.value = dates
  }
})

const filters = computed<HeatmapFilters>(() => ({
  scope: scope.value,
  type: typeFilter.value || null,
  ...usedDates.value,
}))

useRouteQueryReplacement(
  computed(() => {
    const query: Record<string, string> = {}
    if (scope.value === 'visible') {
      query.scope = scope.value
    }
    if (typeFilter.value) {
      query.type = typeFilter.value
    }
    if (startDate.value) {
      query.startDate = startDate.value
    }
    if (endDate.value) {
      query.endDate = endDate.value
    }
    return query
  }),
)

const viewport = ref<MapViewport | null>(null)
const heatmapQuery = useHeatmapQuery(viewport, filters)
const heatmap = heatmapQuery.heatmap
const points = computed(() =>
  heatmap.value ? toHeatPoints(heatmap.value.cells, heatmap.value.maxCount) : [],
)
/** The answer for the current filters and area, not a previous one kept on screen. */
const current = computed(() =>
  heatmapQuery.isPlaceholderData.value ? null : (heatmapQuery.data.value ?? null),
)
const isEmpty = computed(() => current.value !== null && current.value.bounds === null)
const isError = computed(() => heatmapQuery.isError.value)
const errorDescription = computed(
  () => retryWaitMessage(heatmapQuery.error.value, t) ?? t('activities.heatmap.error.description'),
)

const map = ref<InstanceType<typeof HeatmapMap> | null>(null)

/** Fits the map to every matching route. */
function fitToActivities(): void {
  const bounds = heatmap.value?.bounds
  if (bounds) {
    map.value?.fitBounds(bounds)
  }
}

// Fit the map to the routes with the first answer that has any, and again for a new type or new dates, cached or
// fetched. Another scope keeps the view, so both can be compared in the same place.
const fitPending = ref(true)

/** Fits the map once an answer for the current filters is on screen and a fit is due. */
function fitWhenAnswered(): void {
  const bounds = current.value?.bounds
  if (bounds && fitPending.value) {
    fitPending.value = false
    map.value?.fitBounds(bounds)
  }
}

watch([typeFilter, usedDates], () => {
  fitPending.value = true
})
// Each answer is its own object, so a cached answer for new filters is a change too.
watch(current, fitWhenAnswered)

/** Refetches the heatmap after an error. */
function retry(): void {
  void heatmapQuery.refetch()
}
</script>

<template>
  <div class="flex flex-col gap-4">
    <header class="flex flex-col gap-1">
      <h1 class="text-page-title">{{ t('activities.heatmap.title') }}</h1>
      <p class="text-body">{{ t('activities.heatmap.subtitle') }}</p>
    </header>

    <Tabs v-model="scopeModel">
      <TabsList
        class="grid w-full grid-cols-2 sm:w-fit"
        :aria-label="t('activities.heatmap.scope.label')"
      >
        <TabsTrigger value="mine" class="gap-1.5">
          <UserIcon class="size-4" aria-hidden="true" />
          {{ t('activities.heatmap.scope.mine') }}
        </TabsTrigger>
        <TabsTrigger value="visible" class="gap-1.5">
          <UsersIcon class="size-4" aria-hidden="true" />
          {{ t('activities.heatmap.scope.visible') }}
        </TabsTrigger>
      </TabsList>
    </Tabs>

    <Card class="flex flex-col gap-3">
      <div class="flex flex-col gap-3 sm:flex-row sm:items-end">
        <div class="flex flex-col gap-1.5">
          <Label for="heatmap-type-filter">{{ t('activities.heatmap.filters.type') }}</Label>
          <Select
            id="heatmap-type-filter"
            v-model="typeFilter"
            class="w-full sm:w-56"
            :aria-label="t('activities.heatmap.filters.type')"
          >
            <option value="">{{ t('activities.heatmap.filters.allTypes') }}</option>
            <option v-for="code in typeOptions" :key="code" :value="code">
              {{ t(presentActivityType(code).labelKey) }}
            </option>
          </Select>
        </div>

        <div class="flex flex-col gap-1.5">
          <Label for="heatmap-start-date">{{ t('activities.heatmap.filters.from') }}</Label>
          <Input
            id="heatmap-start-date"
            v-model="startDate"
            type="date"
            :max="endDate || undefined"
            :aria-invalid="hasInvalidDates"
            :aria-describedby="hasInvalidDates ? 'heatmap-dates-error' : undefined"
            class="h-9 w-full sm:w-44"
          />
        </div>

        <div class="flex flex-col gap-1.5">
          <Label for="heatmap-end-date">{{ t('activities.heatmap.filters.to') }}</Label>
          <Input
            id="heatmap-end-date"
            v-model="endDate"
            type="date"
            :min="startDate || undefined"
            :aria-invalid="hasInvalidDates"
            :aria-describedby="hasInvalidDates ? 'heatmap-dates-error' : undefined"
            class="h-9 w-full sm:w-44"
          />
        </div>

        <Button
          variant="outline"
          class="gap-1.5 sm:ml-auto"
          :disabled="!heatmap?.bounds"
          @click="fitToActivities"
        >
          <LocateFixed class="size-4" aria-hidden="true" />
          {{ t('activities.heatmap.fit') }}
        </Button>
      </div>

      <p v-if="hasInvalidDates" id="heatmap-dates-error" class="text-field-error" role="alert">
        {{ t('activities.heatmap.filters.invalidDates') }}
      </p>

      <p class="text-hint" role="status" aria-live="polite">
        {{
          heatmapQuery.isFetching.value
            ? t('activities.heatmap.loading')
            : scope === 'visible'
              ? t('activities.heatmap.explanationVisible')
              : t('activities.heatmap.explanation')
        }}
      </p>
    </Card>

    <Card v-if="isError">
      <ErrorState
        :title="t('activities.heatmap.error.title')"
        :description="errorDescription"
        @retry="retry"
      >
        <template #action="{ retry: onRetry }">
          <Button variant="outline" size="sm" @click="onRetry">{{
            t('activities.heatmap.error.retry')
          }}</Button>
        </template>
      </ErrorState>
    </Card>

    <EmptyState
      v-if="isEmpty"
      variant="filtered"
      :title="
        scope === 'visible' ? t('activities.heatmap.emptyVisible') : t('activities.heatmap.empty')
      "
    />

    <Card class="h-120 overflow-hidden p-0 lg:h-160">
      <HeatmapMap
        ref="map"
        :points="points"
        :cell-size-px="heatmap?.cellSizePx ?? 0"
        @viewport-change="viewport = $event"
      />
    </Card>
  </div>
</template>
