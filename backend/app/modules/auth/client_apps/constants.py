"""What an app id looks like, the ids of Endurain's own apps, and the one app whose versions have an id each."""

#: Longest app id stored.
APP_ID_MAX_LENGTH = 255

#: A reverse-domain name in lower case: a custom URL scheme as RFC 8252 section 7.1 asks for one, so an app has the
#: same id whether its redirect address or its sign-in form names it.
APP_ID_PATTERN = r"^[a-z][a-z0-9-]*(\.[a-z0-9-]+)+$"

#: Endurain's own web app: the app of a browser session that names no other. A mobile client may not claim it.
WEB_APP_ID = "com.endurain.web"

#: Endurain's own mobile app, where people also enter data by hand.
MOBILE_APP_ID = "com.endurain.endurain"

#: The part every version of Gadgetbridge has in its id, and the id they share where they count as one app.
GADGETBRIDGE_LABEL = "gadgetbridge"
GADGETBRIDGE_APP_ID = "nodomain.freeyourgadget.gadgetbridge"
