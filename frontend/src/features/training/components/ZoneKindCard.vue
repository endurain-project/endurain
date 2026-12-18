<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { Pencil, RotateCcw } from '@lucide/vue'

import type { EffectiveZones, TrainingSport, ZoneKind, ZoneSet } from '@/features/training/types'
import type { Schemas } from '@/types'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ErrorState } from '@/components/ui/error-state'
import { Select } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import ZoneRangeList from '@/features/training/components/ZoneRangeList.vue'
import {
  ALLOWED_SPORTS_BY_METHOD,
  DEFAULT_ZONE_SPORTS,
  METHODS_BY_KIND,
  TRAINING_SPORTS,
} from '@/features/training/constants'
import { useEffectiveZonesQuery } from '@/features/training/composables/useZones'
import { matchPreset } from '@/features/training/utils/zoneEdges'
import { unresolvedZonesKey } from '@/features/training/utils/zoneFormat'

const props = defineProps<{
  /** What this card's zones divide. */
  kind: ZoneKind
  /** Every saved zone set of the user. */
  zoneSets: ZoneSet[]
  /** The viewer's measurement system, used for the pace display. */
  units: Schemas['Units']
}>()

const emit = defineEmits<{
  edit: [
    target: {
      kind: ZoneKind
      sport: TrainingSport | null
      zoneSet: ZoneSet | null
      current: EffectiveZones | null
    },
  ]
  reset: [zoneSet: ZoneSet]
}>()

const { t } = useI18n()

/** The sports some method of this kind allows; `null` is "all sports", which pace zones lack. */
const sportOptions = computed(() =>
  [null, ...TRAINING_SPORTS].filter((sport) =>
    METHODS_BY_KIND[props.kind].some((method) => ALLOWED_SPORTS_BY_METHOD[method].includes(sport)),
  ),
)

/**
 * The selected sport; `''` is all sports. Starts on the first option with default zones, so the
 * card opens on zones that exist (all sports for heart rate, cycling for power, running for pace).
 */
const withDefaults = sportOptions.value.filter((option) =>
  DEFAULT_ZONE_SPORTS[props.kind].includes(option),
)
const sport = ref<TrainingSport | ''>(
  (withDefaults.length > 0 ? withDefaults[0] : sportOptions.value[0]) ?? '',
)
const sportOrNull = computed<TrainingSport | null>(() => sport.value || null)

const effectiveQuery = useEffectiveZonesQuery(sportOrNull)

/** The zones in force for the selected sport, or `null` when none apply. */
const entry = computed(() => effectiveQuery.data.value?.[props.kind] ?? null)

/** The saved set of exactly this kind and sport, the one an edit replaces and a reset deletes. */
const scopeSet = computed(
  () =>
    props.zoneSets.find((set) => set.kind === props.kind && set.sport === sportOrNull.value) ??
    null,
)

/** Whether the zones in force come from the all-sports set, not one of this sport. */
const isInherited = computed(
  () => entry.value !== null && entry.value.zoneSetId !== null && scopeSet.value === null,
)

const kindName = computed(() => t(`training.zones.kind.${props.kind}.name`))

/** The preset the zones in force are exactly, `null` for custom edges. */
const preset = computed(() =>
  entry.value ? matchPreset(entry.value.method, entry.value.edgesPercent) : null,
)

/** The badge text: the preset the zones are, "Default: " before it for default zones, else "Custom". */
const presetBadge = computed(() => {
  if (!entry.value) {
    return ''
  }
  if (!entry.value.isDefault) {
    return t(`training.zones.preset.${preset.value?.id ?? 'custom'}`)
  }
  return preset.value
    ? t('training.zones.defaultPreset', { name: t(`training.zones.preset.${preset.value.id}`) })
    : t('training.zones.default')
})

/**
 * Whether the form can open: the set of this sport can always be edited, but a new one waits for
 * the zones in force, which it starts from, so a failed read never seeds it from a preset.
 */
const canEdit = computed(() => scopeSet.value !== null || effectiveQuery.isSuccess.value)

/** Asks the parent to open the form for the selected kind and sport. */
function edit(): void {
  emit('edit', {
    kind: props.kind,
    sport: sportOrNull.value,
    zoneSet: scopeSet.value,
    current: entry.value,
  })
}
</script>

<template>
  <Card as="section" class="flex flex-col gap-3" :aria-label="kindName">
    <div class="flex items-start justify-between gap-3">
      <div class="min-w-0">
        <h3 class="text-item-title">{{ kindName }}</h3>
        <p class="text-hint">{{ t(`training.zones.kind.${kind}.description`) }}</p>
      </div>
      <Select
        v-model="sport"
        class="w-40 shrink-0"
        :aria-label="t('training.zones.sportFor', { kind: kindName })"
      >
        <option v-for="option in sportOptions" :key="option ?? 'all'" :value="option ?? ''">
          {{ option ? t(`training.sports.${option}`) : t('training.allSports') }}
        </option>
      </Select>
    </div>

    <div class="flex flex-col gap-2 border-t border-border pt-3">
      <Skeleton v-if="effectiveQuery.isPending.value" class="h-32 rounded-card" aria-busy="true" />

      <ErrorState
        v-else-if="effectiveQuery.isError.value"
        :title="t('training.zones.error.title')"
        :description="t('training.zones.error.description')"
        @retry="effectiveQuery.refetch()"
      >
        <template #action="{ retry: onRetry }">
          <Button variant="outline" @click="onRetry">{{ t('training.zones.error.retry') }}</Button>
        </template>
      </ErrorState>

      <p v-else-if="!entry" class="text-hint">{{ t('training.zones.card.empty') }}</p>

      <template v-else>
        <div class="flex flex-wrap items-center gap-2">
          <p class="text-caption">
            {{
              t('training.zones.card.method', {
                method: t(`training.zones.method.${entry.method}`),
              })
            }}
          </p>
          <Badge v-if="entry.isDefault" variant="secondary">{{ presetBadge }}</Badge>
          <Badge v-else variant="outline">{{ presetBadge }}</Badge>
        </div>
        <p v-if="isInherited" class="text-hint">{{ t('training.zones.card.inherited') }}</p>

        <p v-if="!entry.edges" class="text-hint">
          {{ t(unresolvedZonesKey(entry.method, sportOrNull)) }}
        </p>
        <ZoneRangeList
          v-else
          :preset="preset"
          :kind="kind"
          :sport="sportOrNull"
          :edges="entry.edges"
          :units="units"
        />
      </template>
    </div>

    <div class="flex flex-wrap justify-end gap-2 border-t border-border pt-3">
      <Button
        v-if="scopeSet"
        variant="ghost"
        size="sm"
        :aria-label="t('training.zones.card.resetFor', { kind: kindName })"
        @click="emit('reset', scopeSet)"
      >
        <RotateCcw class="size-4" aria-hidden="true" />
        {{ t('training.zones.card.reset') }}
      </Button>
      <Button
        variant="outline"
        size="sm"
        :disabled="!canEdit"
        :aria-label="t('training.zones.card.editFor', { kind: kindName })"
        @click="edit"
      >
        <Pencil class="size-4" aria-hidden="true" />
        {{ t('training.zones.card.edit') }}
      </Button>
    </div>
  </Card>
</template>
