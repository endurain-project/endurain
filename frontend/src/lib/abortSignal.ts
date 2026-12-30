/**
 * Adds a time limit to a request's abort signal.
 *
 * @param signal - The caller's signal, such as TanStack Query's cancellation, if any.
 * @param timeoutMs - How long the request may take, in milliseconds.
 * @returns A signal that aborts on the caller's or after the time limit, whichever is first.
 */
export function withTimeout(
  signal: AbortSignal | null | undefined,
  timeoutMs: number,
): AbortSignal {
  const timeoutSignal = AbortSignal.timeout(timeoutMs)
  return signal ? AbortSignal.any([signal, timeoutSignal]) : timeoutSignal
}
