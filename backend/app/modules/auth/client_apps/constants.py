"""What an app id looks like, and the ids of Endurain's own apps. No other app is listed."""

#: Longest app id stored.
APP_ID_MAX_LENGTH = 255

#: A reverse-domain name in lower case: a custom URL scheme as RFC 8252 section 7.1 asks for one, so an app has the
#: same id whether its redirect address or its sign-in form names it.
APP_ID_PATTERN = r"^[a-z][a-z0-9-]*(\.[a-z0-9-]+)+$"

#: Endurain's own web app: the app of a browser session that names no other. A mobile client may not claim it.
WEB_APP_ID = "com.endurain.web"

#: Endurain's own mobile app, where people also enter data by hand.
MOBILE_APP_ID = "com.endurain.endurain"
