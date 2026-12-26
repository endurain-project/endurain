import { describe, expect, it } from 'vitest'

/**
 * How the features may depend on each other. A page (a file in a feature's `views/`) is loaded by the router alone, so
 * it may combine any features. Every other file may use another feature, but the features must not depend on each other
 * in a circle, and nothing but the router loads a page.
 *
 * The app shell (the entry point, the router, the layout and the pages of no feature) puts the features together. All
 * other code outside the features is shared by them, so it uses neither a feature nor the shell. Of a feature, only the
 * pages may use the shell.
 */

const sources = import.meta.glob<string>(
  ['../**/*.{ts,vue}', '!../__tests__/**', '!../types/api.generated.ts'],
  { query: '?raw', import: 'default', eager: true },
)

/** The files and folders under `src` that make up the app shell. */
const SHELL = ['main.ts', 'App.vue', 'router', 'views', 'components/layout']

/** An import of one file under `src` by another. */
interface SourceImport {
  file: string
  target: string
}

/** An import of one feature's file by another feature. */
interface FeatureImport {
  file: string
  from: string
  target: string
  to: string
}

/** Resolves what an import names to a path under `src`, e.g. `features/gears/types`. */
function resolveTarget(file: string, specifier: string): string {
  return specifier.startsWith('@/')
    ? specifier.slice('@/'.length)
    : new URL(specifier, `file:///${file}`).pathname.slice(1)
}

const sourceImports: SourceImport[] = Object.entries(sources).flatMap(([path, source]) => {
  const file = path.replace('../', '')
  return [...source.matchAll(/(?:from|import)\s*\(?\s*'((?:@\/|\.)[^']+)'/g)].map((match) => ({
    file,
    target: resolveTarget(file, match[1]!),
  }))
})

const isFeature = (path: string) => path.startsWith('features/')
const isShell = (path: string) => SHELL.some((part) => path === part || path.startsWith(`${part}/`))

/** The imports of a feature's file by a feature, their paths under `src/features`, e.g. `gears/types`. */
const imports: FeatureImport[] = sourceImports
  .filter(({ file, target }) => isFeature(file) && isFeature(target))
  .map((used) => {
    const file = used.file.slice('features/'.length)
    const target = used.target.slice('features/'.length)
    return { file, from: file.split('/')[0]!, target, to: target.split('/')[0]! }
  })

const isPage = (path: string) => path.split('/')[1] === 'views'

/** One import for each feature another one uses, without what the pages combine. */
const uses = new Map<string, Map<string, FeatureImport>>()
for (const used of imports) {
  if (used.from !== used.to && !isPage(used.file)) {
    const targets = uses.get(used.from) ?? new Map<string, FeatureImport>()
    uses.set(used.from, targets.set(used.to, targets.get(used.to) ?? used))
  }
}

/** Finds the shortest way from a feature back to itself, as the imports along it. */
function shortestCircle(feature: string): FeatureImport[] {
  const seen = new Set<string>()
  const pending: FeatureImport[][] = [...(uses.get(feature)?.values() ?? [])].map((used) => [used])
  for (const path of pending) {
    const { to } = path[path.length - 1]!
    if (to === feature) return path
    if (seen.has(to)) continue
    seen.add(to)
    pending.push(...[...(uses.get(to)?.values() ?? [])].map((used) => [...path, used]))
  }
  return []
}

describe('feature boundaries', () => {
  it('reads the imports between features', () => {
    expect(imports.some(({ from, to }) => from !== to)).toBe(true)
  })

  it('has no features that depend on each other in a circle', () => {
    const [circular = []] = [...uses.keys()]
      .map(shortestCircle)
      .filter((path) => path.length > 0)
      .sort((a, b) => a.length - b.length)
      .map((path) => path.map(({ file, target }) => `${file} -> ${target}`))

    expect(circular).toEqual([])
  })

  it('has no feature that loads a page', () => {
    const pages = imports
      .filter(({ target }) => isPage(target))
      .map(({ file, target }) => `${file} -> ${target}`)

    expect(pages).toEqual([])
  })

  it('has no shared code that uses a feature or the app shell', () => {
    const refused = sourceImports
      .filter(({ file }) => !isFeature(file) && !isShell(file))
      .filter(({ target }) => isFeature(target) || isShell(target))
      .map(({ file, target }) => `${file} -> ${target}`)

    expect(refused).toEqual([])
  })

  it('has no feature that uses the app shell outside its pages', () => {
    const refused = sourceImports
      .filter(({ file }) => isFeature(file) && !isPage(file.slice('features/'.length)))
      .filter(({ target }) => isShell(target))
      .map(({ file, target }) => `${file} -> ${target}`)

    expect(refused).toEqual([])
  })
})
