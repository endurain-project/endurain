/**
 * The names of apps this build knows, by `app_id`. Only for a nicer label: an app that is not listed is shown by
 * the name it sent and its id, so a new app needs no entry here.
 */
const CLIENT_APP_NAMES: ReadonlyMap<string, string> = new Map([
  ['com.endurain.web', 'Endurain Web'],
  ['com.endurain.endurain', 'Endurain Mobile'],
])

/**
 * Names an app this build knows. Each version of Gadgetbridge has an id of its own; all of them have one name.
 *
 * @param appId - The id the app signed in with.
 * @returns The app's name, or `undefined` for an app this build does not know.
 */
export function knownAppName(appId: string): string | undefined {
  return appId.split('.').includes('gadgetbridge') ? 'Gadgetbridge' : CLIENT_APP_NAMES.get(appId)
}
