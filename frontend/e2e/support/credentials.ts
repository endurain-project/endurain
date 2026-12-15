import { randomBytes } from 'node:crypto'

/**
 * Builds a password that passes the default policy (at least 15 characters,
 * not common, not the username or email) and is unique per call.
 *
 * @returns A throwaway password.
 */
export function newPassword(): string {
  return `Pw-${randomBytes(12).toString('hex')}`
}

/** A throwaway account an E2E spec signs in as. */
export interface Account {
  name: string
  username: string
  email: string
  password: string
}

/**
 * Builds the details of a unique throwaway account.
 *
 * @param prefix - Short label that makes the username readable in failures.
 * @returns The account details.
 */
export function newAccount(prefix: string): Account {
  const id = randomBytes(4).toString('hex')
  return {
    name: `E2E ${prefix} ${id}`,
    username: `${prefix}-${id}`,
    email: `${prefix}-${id}@example.com`,
    password: newPassword(),
  }
}
