import '@fontsource-variable/inter'
import './assets/main.css'

import { createApp } from 'vue'
import { createPinia } from 'pinia'

import App from './App.vue'
import router from './router'
import i18n, { getInitialLocale, loadLocaleMessages, setI18nLocale } from './i18n'
import { initTheme } from './composables/useTheme'
import { loadAppConfig, useAppConfig } from './features/config/composables/useAppConfig'
import { useTelemetry } from './composables/useTelemetry'
import { useToasts } from './composables/useToasts'
import { VueQueryPlugin, vueQueryOptions } from './plugins/vueQuery'
import { registerRenderProviders } from './providers'
import { onSessionEndedElsewhere } from './lib/sessionChannel'
import { onMfaEnrolmentRequired } from './services/mfaEnrolment'
import { onSessionExpired } from './services/sessionExpiry'
import { onSessionReplaced } from './services/sessionReplaced'
import { onUpgradeInProgress } from './services/upgradeInProgress'
import { useAuthStore } from './features/auth/stores/auth'
import { markUpgradeInProgress } from './features/upgrade/composables/useUpgradeInProgress'

// Apply the theme synchronously, before any async work, to avoid a flash of
// the wrong color scheme on first paint.
initTheme()

/**
 * Boots the application after runtime config and the initial locale are
 * loaded, avoiding a flash of untranslated content.
 */
async function bootstrap(): Promise<void> {
  // Registered first, so the first request the upgrading server refuses (the configuration) shows the upgrade screen.
  onUpgradeInProgress(markUpgradeInProgress)
  const initialLocale = getInitialLocale()
  await Promise.all([loadAppConfig(), loadLocaleMessages(initialLocale)])
  setI18nLocale(initialLocale)

  // Register the concrete map/chart renderers in the background so their heavy
  // libraries load as separate chunks without delaying first paint.
  const { config } = useAppConfig()
  void registerRenderProviders({
    tileUrl: config.value.map.tileUrl,
    attribution: config.value.map.attribution,
  }).catch((error: unknown) => {
    useTelemetry().captureError(error, { scope: 'registerRenderProviders' })
  })

  const app = createApp(App)
  const pinia = createPinia()

  app.config.errorHandler = (error, _instance, info) => {
    useTelemetry().captureError(error, { info })
    useToasts().error(i18n.global.t('app.error.toast'))
  }

  app.use(pinia)
  app.use(i18n)
  app.use(VueQueryPlugin, vueQueryOptions)

  // When a mid-session token refresh fails terminally, drop local auth state
  // and send the user to the login screen with an explanatory message.
  const authStore = useAuthStore()
  onSessionExpired(() => {
    if (authStore.expireSession() && router.currentRoute.value.name !== 'login') {
      void router.replace({ name: 'login', query: { sessionExpired: 'true' } })
    }
  })
  // Someone signed in elsewhere in this browser: load the page again as that account instead of mixing the two.
  onSessionReplaced(() => {
    window.location.reload()
  })
  // When the server requires MFA of this account and it has none, only the enrolment page is open to it.
  onMfaEnrolmentRequired(() => {
    authStore.requireMfaEnrolment()
    if (router.currentRoute.value.name !== 'mfa-enrolment') {
      void router.replace({ name: 'mfa-enrolment' })
    }
  })
  // A logout or expiry in another tab ends this tab's session too.
  onSessionEndedElsewhere(() => {
    if (authStore.handleSessionExpired() && router.currentRoute.value.name !== 'login') {
      void router.replace({ name: 'login', query: { sessionExpired: 'true' } })
    }
  })

  await authStore.restoreSession()

  app.use(router)

  await router.isReady()

  app.mount('#app')
}

void bootstrap().catch((error: unknown) => {
  useTelemetry().captureError(error, { scope: 'bootstrap', fatal: true })
  const message = document.createElement('p')
  message.className = 'p-8 font-sans'
  message.textContent = 'Something went wrong while starting the app. Please refresh.'
  document.body.replaceChildren(message)
})
