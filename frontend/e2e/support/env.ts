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

/**
 * Whether the suite runs against the split layout (`E2E_LAYOUT=split`), where the
 * `endurain-web` image serves the app, rather than against the single image.
 */
export const SPLIT_LAYOUT = process.env.E2E_LAYOUT === 'split'
