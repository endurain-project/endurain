/**
 * Decouples the HTTP layer from the app shell, as `mfaEnrolment` does: a refusal that says the server is upgrading
 * its stored data shows the upgrade screen, without the low-level fetch code importing the feature that renders it.
 * One handler, registered once during bootstrap.
 */
type UpgradeInProgressHandler = () => void

let handler: UpgradeInProgressHandler | null = null

/**
 * Registers the handler invoked when the server refuses a request because it is upgrading its stored data. Call once
 * during bootstrap; pass `null` to clear (e.g. in tests).
 *
 * @param next - The handler to install, or `null` to remove it.
 */
export function onUpgradeInProgress(next: UpgradeInProgressHandler | null): void {
  handler = next
}

/**
 * Signals that the server is upgrading its stored data and refuses the API until it is done.
 * No-op when no handler is registered.
 */
export function emitUpgradeInProgress(): void {
  handler?.()
}
