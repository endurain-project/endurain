/**
 * Reads an environment variable that global setup is expected to have set.
 *
 * @param name - Variable name.
 * @returns Its value.
 */
export function requireEnv(name: string): string {
  const value = process.env[name]
  if (!value) {
    throw new Error(`${name} is not set; global setup did not run`)
  }
  return value
}
