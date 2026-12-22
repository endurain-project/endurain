# Apps on the same origin

An app served from the same origin as Endurain, for example under another path of the same host, can use Endurain's light or dark theme and sign out together with it. This page is the contract for both. The names and values on it are stable: a change to one of them is announced as a breaking change in the release notes.

Both work only within one browser and one origin, which is the same scheme, host and port. An app on a subdomain or another port sees neither.

## Theme preference

Endurain keeps the theme the user chose in `localStorage`:

| Key | Stored value | Meaning |
| --- | ------------ | ------- |
| `endurain:theme` | `"light"` | The user chose the light theme |
| `endurain:theme` | `"dark"` | The user chose the dark theme |
| `endurain:theme` | No entry | The user made no choice: follow the system setting (`prefers-color-scheme`) |

The value is JSON, so the double quotes are part of the stored string. Parse it with `JSON.parse` instead of comparing the raw string with `dark`.

```js
function endurainTheme() {
  const stored = localStorage.getItem('endurain:theme')
  if (stored !== null) {
    return JSON.parse(stored)
  }
  return matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}
```

- **It survives sign-out.** The theme belongs to the browser, not to the account, so the entry stays when the user signs out or the session expires.
- **Follow a change while your app is open** with the `storage` event of `window`, which the browser fires in the other tabs when the entry changes. While there is no entry, listen to the `change` event of the media query too.
- **Endurain reads the entry when it loads.** An open Endurain tab does not follow a change made in another tab until it is reloaded.

Do not store entries of your own under the `endurain:` prefix. When the session ends, Endurain removes every entry under it except its own device preferences, such as the theme.

## Session channel

Endurain tells the other tabs of the browser that the session ended over a [`BroadcastChannel`](https://developer.mozilla.org/en-US/docs/Web/API/BroadcastChannel):

| Part | Value |
| ---- | ----- |
| Channel name | `endurain:session` |
| Message | The string `session-ended` |

```js
const channel = new BroadcastChannel('endurain:session')

channel.onmessage = (event) => {
  if (event.data === 'session-ended') {
    // End your app's own session here.
  }
}

// After your app has ended the Endurain session on the server:
channel.postMessage('session-ended')
```

Ignore a message you do not know, as Endurain does.

### When Endurain sends it

- The user signed out, and the server confirmed it. A sign-out that fails sends nothing, because the session is still alive.
- The user signed out of every session, forgot every known device or deleted the account, and the server confirmed it.
- The session of a signed-in tab ended on the server, for example because it expired or was revoked, and the tab found out when it tried to renew its access token.

A session can also end while no Endurain tab is open, for example when it expires or is revoked from another device. No message is sent then, so your app must also handle a session that ended without one.

### What Endurain does when it receives it

Each open Endurain tab drops its access token, its cached data and the user's entries in `localStorage`, and closes its [realtime](realtime.md) connection. A tab that was signed in then shows the login page with a notice that the session expired. The theme preference stays.

The tab does not call the server and does not send the message again. The message alone therefore does not end the session: the refresh cookie stays valid, and a reload signs the user in again. End the session on the server first, with [logout](authentication.md#logout), and then send the message.
