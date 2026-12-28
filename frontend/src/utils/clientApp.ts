import { CLIENT_APP_NAMES } from '@/constants/clientApps'

/**
 * The app a session or an upload came from, as the app names itself.
 *
 * @property appId - Reverse-domain name of the app, or null when it is not known.
 * @property appName - The name the app gave itself; without an id, the name of the API key.
 */
export interface ClientApp {
  appId: string | null
  appName: string | null
}

/**
 * Names an app for display. An app this build does not know is shown with its id beside the name it gave
 * itself, because anyone can pick a name.
 *
 * @param app - The app to name.
 * @returns The label, or `null` when nothing is known of the app.
 */
export function clientAppLabel(app: ClientApp): string | null {
  if (app.appId === null) {
    return app.appName
  }
  const known = CLIENT_APP_NAMES.get(app.appId)
  if (known !== undefined) {
    return known
  }
  return app.appName === null ? app.appId : `${app.appName} (${app.appId})`
}
