<script setup lang="ts">
import { computed, watch } from 'vue'
import { LoaderCircle } from '@lucide/vue'
import { useI18n } from 'vue-i18n'

import LocaleSwitcher from '@/components/LocaleSwitcher.vue'
import ThemeToggle from '@/components/ThemeToggle.vue'
import { useUpgradeStatusQuery } from '@/features/upgrade/composables/useUpgradeInProgress'

const { t } = useI18n()
const { data: status } = useUpgradeStatusQuery()

// The message of each step the frontend knows, by the walk the server names; any other step gets the generic one.
const STEP_MESSAGES: Partial<Record<string, string>> = {
  activity_reprocess: 'app.upgrade.steps.activityReprocess',
  activity_merge: 'app.upgrade.steps.activityMerge',
}

// What the current step has left, once the server has reported it.
const progress = computed(() => {
  const current = status.value
  if (!current?.in_progress || current.step === null || current.remaining === null) {
    return null
  }
  return t(STEP_MESSAGES[current.step] ?? 'app.upgrade.stepOther', { remaining: current.remaining })
})

// A full reload re-runs bootstrap against the upgraded server.
watch(
  () => status.value?.in_progress,
  (inProgress) => {
    if (inProgress === false) {
      window.location.reload()
    }
  },
)
</script>

<template>
  <div
    class="flex min-h-svh flex-col items-center justify-center bg-background p-4 text-foreground"
  >
    <div class="w-full max-w-xl rounded-card border border-border bg-card p-6 text-center sm:p-8">
      <div
        class="mb-6 flex flex-wrap items-center justify-center gap-3 border-b border-border pb-5"
      >
        <LocaleSwitcher />
        <ThemeToggle />
      </div>
      <div role="status" aria-live="polite">
        <div class="mb-4 flex justify-center text-muted-foreground">
          <LoaderCircle
            class="size-10 animate-spin motion-reduce:animate-none"
            aria-hidden="true"
          />
        </div>
        <h1 class="mb-3 text-section-heading">{{ t('app.upgrade.title') }}</h1>
        <p class="text-body">{{ t('app.upgrade.message') }}</p>
        <p v-if="progress" class="mt-4 text-body font-medium" data-testid="upgrade-progress">
          {{ progress }}
        </p>
      </div>
    </div>
  </div>
</template>
