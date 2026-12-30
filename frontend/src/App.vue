<script setup lang="ts">
import { computed, watch } from 'vue'
import { RouterView, useRoute } from 'vue-router'

import AppNavbar from '@/components/layout/AppNavbar.vue'
import AppBottomNav from '@/components/layout/AppBottomNav.vue'
import AppFooter from '@/components/layout/AppFooter.vue'
import ErrorBoundary from '@/components/layout/ErrorBoundary.vue'
import LocaleSwitcher from '@/components/layout/LocaleSwitcher.vue'
import ToastHost from '@/components/layout/ToastHost.vue'
import { Card } from '@/components/ui/card'
import { clearPinnedActivities } from '@/features/activities/composables/usePinnedActivities'
import SessionRestoreErrorOverlay from '@/features/auth/components/SessionRestoreErrorOverlay.vue'
import { useAuthStore } from '@/features/auth/stores/auth'
import ConfigErrorOverlay from '@/features/config/components/ConfigErrorOverlay.vue'
import { useAppConfig } from '@/features/config/composables/useAppConfig'
import UpgradeInProgressOverlay from '@/features/upgrade/components/UpgradeInProgressOverlay.vue'
import { useUpgradeInProgress } from '@/features/upgrade/composables/useUpgradeInProgress'

const route = useRoute()
const auth = useAuthStore()

// The uploads pinned to the feed belong to the user whose session ends, and a sign-in does not reload the page. Cleared
// at once, before anything can render the feed for the next user.
watch(
  () => auth.isAuthenticated,
  (isAuthenticated) => {
    if (!isAuthenticated) {
      clearPinnedActivities()
    }
  },
  { flush: 'sync' },
)

// Set at boot when the backend host is unreachable (misconfigured
// ENDURAIN_HOST); when set, nothing else can work so we block the whole shell.
const { configError } = useAppConfig()

// Set when the server refused a request because it is upgrading its stored data; it refuses every other one too.
const { upgradeInProgress } = useUpgradeInProgress()

// Auth screens (login/signup) render bare — no navbar, footer, or bottom nav.
const showChrome = computed(() => !route.meta.bare)
// Wrap content views in the shared card container. Bare screens
// (login) and cardless views (menu) supply their own surfaces and opt out.
const showCard = computed(() => showChrome.value && !route.meta.cardless)
</script>

<template>
  <!-- Ahead of the session overlay: while the server upgrades, the session check is refused too. -->
  <UpgradeInProgressOverlay v-if="upgradeInProgress"><LocaleSwitcher /></UpgradeInProgressOverlay>
  <ConfigErrorOverlay v-else-if="configError"><LocaleSwitcher /></ConfigErrorOverlay>
  <!-- The server could not be asked about the session, so signed-in state is unknown: offer a retry. -->
  <SessionRestoreErrorOverlay v-else-if="auth.restoreFailed">
    <LocaleSwitcher />
  </SessionRestoreErrorOverlay>
  <div v-else class="flex min-h-svh flex-col bg-background text-foreground">
    <AppNavbar v-if="showChrome" />
    <main class="flex flex-1 flex-col">
      <!-- With the chrome, the container fills the height between the navbar and the footer, so a view can grow
           into it; bare screens centre vertically instead. -->
      <div
        class="mx-auto w-full max-w-7xl px-3 py-3 sm:px-3 sm:py-3"
        :class="showChrome ? 'flex flex-1 flex-col' : 'my-auto'"
      >
        <ErrorBoundary>
          <Card v-if="showCard" padding="lg">
            <RouterView />
          </Card>
          <RouterView v-else />
        </ErrorBoundary>
      </div>
    </main>
    <!-- Footer on the desktop shell only; on mobile it lives in the menu view. -->
    <AppFooter v-if="showChrome" class="hidden lg:block" />
    <AppBottomNav v-if="showChrome" />
    <ToastHost :below-navbar="showChrome" />
  </div>
</template>
