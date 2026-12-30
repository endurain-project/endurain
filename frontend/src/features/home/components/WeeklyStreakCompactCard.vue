<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import type { WeeklyStreak } from '@/features/streaks/types'

import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { cn } from '@/lib/utils'
import StreakRing from '@/features/home/components/StreakRing.vue'
import StreakWeekDays from '@/features/home/components/StreakWeekDays.vue'
import { useStreakStatus } from '@/features/home/composables/useStreakStatus'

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
const { weekText, atRiskText } = useStreakStatus(() => props.streak)
</script>

<template>
  <!-- Shown only once there is a streak, so a user who keeps none never sees a placeholder disappear. -->
  <Card v-if="streak" class="flex flex-col gap-3" data-testid="weekly-streak-compact">
    <div class="flex flex-wrap items-baseline justify-between gap-x-3">
      <h2 class="text-item-title">{{ t('home.streak.title') }}</h2>
      <p :class="cn('text-hint', streak.isCurrentWeekMet && 'text-goal')" data-testid="streak-week">
        {{ weekText }}
      </p>
    </div>

    <div class="flex items-center gap-3">
      <div class="flex w-16 shrink-0 flex-col items-center gap-1">
        <StreakRing :streak="streak" class="size-13" />
        <p class="text-center text-xs font-medium" data-testid="streak-current">
          {{
            t('home.streak.weeks', { count: streak.currentStreakWeeks }, streak.currentStreakWeeks)
          }}
        </p>
      </div>
      <StreakWeekDays class="flex-1" :streak="streak" />
    </div>

    <p v-if="atRiskText" class="text-hint text-warning" data-testid="streak-at-risk">
      {{ atRiskText }}
    </p>
  </Card>

  <Card
    v-else-if="streak === undefined && isError"
    class="flex items-center gap-3"
    data-testid="weekly-streak-compact"
  >
    <p class="min-w-0 flex-1 text-hint" role="alert">{{ t('home.streak.loadError') }}</p>
    <Button variant="outline" size="sm" @click="emit('retry')">
      {{ t('home.feed.error.retry') }}
    </Button>
  </Card>
</template>
