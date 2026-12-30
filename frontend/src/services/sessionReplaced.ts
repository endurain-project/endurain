/**
 * Decouples the HTTP layer from the app shell, as `sessionExpiry` does: a refresh answered for another session than
 * the page holds starts the page again, without the low-level fetch code reaching for the window. One handler,
 * registered once during bootstrap.
 */
type SessionReplacedHandler = () => void

let handler: SessionReplacedHandler | null = null

/**
 * Registers the handler invoked when the browser's session is no longer the one this page was signed in with. Call
 * once during bootstrap; pass `null` to clear (e.g. in tests).
 *
 * @param next - The handler to install, or `null` to remove it.
 */
export function onSessionReplaced(next: SessionReplacedHandler | null): void {
  handler = next
}

/**
 * Signals that another sign-in in this browser replaced the session of this page.
 * No-op when no handler is registered.
 */
export function emitSessionReplaced(): void {
  handler?.()
}
