<script setup lang="ts">
import { computed, nextTick, ref, useTemplateRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ArrowDown, ArrowUp, LoaderCircle } from '@lucide/vue'

import type { HealthDataSource, HealthSourcePriority } from '@/features/health/types'

import HealthSourceLabel from '@/features/health/components/HealthSourceLabel.vue'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { useToasts } from '@/composables/useToasts'
import { isStaleWrite } from '@/services/ifMatch'
import { useReplaceSourcePriorityMutation } from '@/features/health/composables/useHealth'

/** The most sources the server takes in an order; it places the ones left out after them. */
const MAX_ORDERED_SOURCES = 50

const props = defineProps<{
  /** The card's heading, naming the metric. */
  title: string
  /** The saved order of the metric's data sources. */
  priority: HealthSourcePriority
  /** Every data source of the user. */
  sources: HealthDataSource[]
  /** Names a data source. */
  sourceLabel: (source: HealthDataSource) => string
}>()

const { t } = useI18n()
const toasts = useToasts()
const replaceMutation = useReplaceSourcePriorityMutation()

/** The order on screen, which the user can change before saving it. */
const order = ref<string[]>([])

// A saved order that changed, here or elsewhere, replaces the one on screen.
watch(
  () => props.priority,
  (priority) => {
    order.value = [...priority.dataSourceIds]
  },
  { immediate: true },
)

const orderedSources = computed(() =>
  order.value.flatMap((id) => props.sources.find((source) => source.id === id) ?? []),
)
const isChanged = computed(() =>
  order.value.some((id, index) => id !== props.priority.dataSourceIds[index]),
)

const list = useTemplateRef<HTMLOListElement>('list')

/**
 * Moves a source one place and keeps the keyboard focus on it: on the button that was pressed, or
 * on the other one when the source reached that end of the list.
 *
 * @param index - The source's place.
 * @param offset - `-1` to move it up, `1` to move it down.
 */
async function move(index: number, offset: -1 | 1): Promise<void> {
  const [moved] = order.value.splice(index, 1)
  if (moved === undefined) {
    return
  }
  const target = index + offset
  order.value.splice(target, 0, moved)
  await nextTick()
  const buttons = list.value?.children[target]?.querySelectorAll('button')
  const pressed = buttons?.[offset === -1 ? 0 : 1]
  const other = buttons?.[offset === -1 ? 1 : 0]
  ;(pressed?.disabled ? other : pressed)?.focus()
}

/** Saves the order on screen. */
function save(): void {
  replaceMutation.mutate(
    {
      metric: props.priority.metric,
      dataSourceIds: order.value.slice(0, MAX_ORDERED_SOURCES),
      version: props.priority.version,
    },
    {
      onSuccess: () => toasts.success(t('health.sources.priority.success')),
      onError: (error) => {
        toasts.error(isStaleWrite(error) ? t('app.staleError') : t('health.sources.saveError'))
      },
    },
  )
}
</script>

<template>
  <Card as="section" class="flex flex-col gap-3" :aria-label="title">
    <h3 class="text-card-heading">{{ title }}</h3>
    <ol ref="list" class="divide-y divide-border">
      <li
        v-for="(source, index) in orderedSources"
        :key="source.id"
        class="flex items-center justify-between gap-3 py-2"
      >
        <div class="flex min-w-0 items-center gap-2 text-body">
          <span aria-hidden="true">{{ index + 1 }}</span>
          <HealthSourceLabel :provider="source.provider" :label="sourceLabel(source)" />
        </div>
        <div class="flex shrink-0 items-center gap-1">
          <Button
            variant="ghost"
            size="icon-sm"
            :aria-label="t('health.sources.priority.moveUp', { source: sourceLabel(source) })"
            :disabled="index === 0 || replaceMutation.isPending.value"
            @click="move(index, -1)"
          >
            <ArrowUp class="size-4" aria-hidden="true" />
          </Button>
          <Button
            variant="ghost"
            size="icon-sm"
            :aria-label="t('health.sources.priority.moveDown', { source: sourceLabel(source) })"
            :disabled="index === orderedSources.length - 1 || replaceMutation.isPending.value"
            @click="move(index, 1)"
          >
            <ArrowDown class="size-4" aria-hidden="true" />
          </Button>
        </div>
      </li>
    </ol>
    <Button
      class="self-start"
      :disabled="!isChanged || replaceMutation.isPending.value"
      @click="save"
    >
      <LoaderCircle
        v-if="replaceMutation.isPending.value"
        class="size-4 animate-spin"
        aria-hidden="true"
      />
      {{ t('health.sources.save') }}
    </Button>
  </Card>
</template>
