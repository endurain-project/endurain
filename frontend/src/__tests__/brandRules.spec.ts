import { readdirSync, readFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'

const SRC_DIR = join(process.cwd(), 'src')

// docs/developer-guide/brand-and-ux-guidelines.md: flat surfaces with no gradients, and weights 400 and 500 only.
const FORBIDDEN = [
  { rule: 'a gradient', pattern: /\bbg-(?:gradient|linear|radial|conic)-/ },
  { rule: 'a weight above 500', pattern: /\bfont-(?:semibold|bold|extrabold|black)\b/ },
]

function listSourceFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name)
    if (entry.isDirectory()) {
      return entry.name === '__tests__' ? [] : listSourceFiles(path)
    }
    return /\.(vue|ts)$/.test(entry.name) && !entry.name.endsWith('.spec.ts') ? [path] : []
  })
}

describe('brand rules', () => {
  it.each(FORBIDDEN)('no source uses $rule', ({ pattern }) => {
    const offenders = listSourceFiles(SRC_DIR)
      .filter((path) => pattern.test(readFileSync(path, 'utf8')))
      .map((path) => relative(SRC_DIR, path))

    expect(offenders).toEqual([])
  })
})
