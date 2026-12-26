import { describe, expect, it } from 'vitest'

/**
 * How the features may depend on each other. A page (a file in a feature's `views/`) is loaded by the router alone, so
 * it may combine any features. Every other file may use another feature, but the features must not depend on each other
 * in a circle, and nothing but the router loads a page.
 */

const sources = import.meta.glob<string>('../features/**/*.{ts,vue}', {
  query: '?raw',
  import: 'default',
  eager: true,
})

/** An import of one feature's file by another feature. */
interface FeatureImport {
  file: string
  from: string
  target: string
  to: string
}

/** The path of a file under `src/features`, e.g. `gears/types.ts`. */
const files = Object.entries(sources).map(([path, source]) => ({
  file: path.replace('../features/', ''),
  source,
}))

/** Resolves what an import names to a path under `src/features`, or `null` when it is outside. */
function resolveTarget(file: string, specifier: string): string | null {
  if (specifier.startsWith('@/')) {
    return specifier.startsWith('@/features/') ? specifier.slice('@/features/'.length) : null
  }
  const target = new URL(specifier, `file:///features/${file}`).pathname
  return target.startsWith('/features/') ? target.slice('/features/'.length) : null
}

const imports: FeatureImport[] = files.flatMap(({ file, source }) =>
  [...source.matchAll(/(?:from|import)\s*\(?\s*'((?:@\/|\.)[^']+)'/g)].flatMap((match) => {
    const target = resolveTarget(file, match[1]!)
    return target === null
      ? []
      : [{ file, from: file.split('/')[0]!, target, to: target.split('/')[0]! }]
  }),
)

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
})
