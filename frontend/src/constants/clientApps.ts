/**
 * The names of apps this build knows, by `app_id`. Only for a nicer label: an app that is not listed is shown by
 * the name it sent and its id, so a new app needs no entry here.
 */
export const CLIENT_APP_NAMES: ReadonlyMap<string, string> = new Map([
  ['com.endurain.web', 'Endurain Web'],
  ['com.endurain.endurain', 'Endurain Mobile'],
  ['nodomain.freeyourgadget.gadgetbridge', 'Gadgetbridge'],
  ['nodomain.freeyourgadget.gadgetbridge.nightly', 'Gadgetbridge'],
  ['nodomain.freeyourgadget.gadgetbridge.nightly-nopebble', 'Gadgetbridge'],
  ['com.espruino.gadgetbridge.banglejs', 'Gadgetbridge'],
  ['com.espruino.gadgetbridge.banglejs.nightly', 'Gadgetbridge'],
  ['com.espruino.gadgetbridge.banglejs.nightly-nopebble', 'Gadgetbridge'],
])
