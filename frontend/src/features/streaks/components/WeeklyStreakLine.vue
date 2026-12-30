<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { Flame } from '@lucide/vue'

import type { WeeklyStreak } from '@/features/streaks/types'

import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { cn } from '@/lib/utils'
import { useStreakStatus } from '@/features/streaks/composables/useStreakStatus'

const props = defineProps<{
  /** The signed-in user's streak; `undefined` until it is read, and `null` when they keep none. */
  streak: WeeklyStreak | null | undefined
  /** Whether the streak could not be read. */
  isError?: boolean
}>()

const emit = defineEmits<{
  /** Emitted when the user asks to read the streak again. */
  retry: []
}>()

const { t } = useI18n()
const { flameClass, weekText, atRiskText } = useStreakStatus(() => props.streak)

/** The current streak and the current week, in one line. */
const text = computed(() => {
  const count = props.streak?.currentStreakWeeks ?? 0
  return t('home.streak.line', {
    streak: count > 0 ? t('home.streak.weeks', { count }, count) : t('home.streak.none'),
    week: weekText.value,
  })
})
</script>

<template>
  <!-- Shown only once there is a streak, so a user who keeps none never sees a placeholder disappear. -->
  <Card
    v-if="streak || (streak === undefined && isError)"
    class="flex items-center gap-3"
    data-testid="weekly-streak-line"
  >
    <template v-if="streak">
      <div :class="cn('flex size-8 shrink-0 items-center justify-center rounded-full', flameClass)">
        <Flame class="size-4" aria-hidden="true" />
      </div>
      <p class="min-w-0 text-hint text-foreground">
        <span class="sr-only">{{ t('home.streak.title') }}:</span>
        {{ text }}
        <span v-if="atRiskText" class="sr-only">{{ atRiskText }}</span>
      </p>
    </template>

    <template v-else>
      <p class="min-w-0 flex-1 text-hint" role="alert">{{ t('home.streak.loadError') }}</p>
      <Button variant="outline" size="sm" @click="emit('retry')">
        {{ t('home.feed.error.retry') }}
      </Button>
    </template>
  </Card>
</template>
