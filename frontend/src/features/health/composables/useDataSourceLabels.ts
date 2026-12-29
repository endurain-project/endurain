import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { HealthDataSource } from '@/features/health/types'

import { useDataSourcesQuery } from '@/features/health/composables/useHealth'
import { knownAppName } from '@/constants/clientApps'
import { providerLabel } from '@/constants/providerBrands'
import { useApiKeysQuery } from '@/features/security/composables/useSecurity'
import { clientAppLabel } from '@/utils/clientApp'

/**
 * Names the user's health data sources. A client source has its label, or else the name of its app or the
 * prefix of the API key that writes with it, and says which app it relays the data of.
 *
 * @returns The queries the names come from, and the functions that read them.
 */
export function useDataSourceLabels() {
  const { t } = useI18n()
  const sourcesQuery = useDataSourcesQuery()
  const apiKeysQuery = useApiKeysQuery()

  const keyPrefixes = computed(
    () => new Map((apiKeysQuery.data.value ?? []).map((key) => [key.id, key.keyPrefix])),
  )

  /** The prefix of the API key that writes with a source, or `null` when it has none. */
  function keyPrefix(source: HealthDataSource): string | null {
    return source.apiKeyId === null ? null : (keyPrefixes.value.get(source.apiKeyId) ?? null)
  }

  /** The name of what writes with a client source: its app or its API key. */
  function writerLabel(source: HealthDataSource): string {
    // An app this build does not know keeps its id beside its name, because anyone can pick a name.
    if (
      source.appId !== null &&
      (source.name === null || knownAppName(source.appId) === undefined)
    ) {
      return clientAppLabel({ appId: source.appId, appName: source.name }) ?? source.appId
    }
    if (source.name !== null) {
      return source.name
    }
    const prefix = keyPrefix(source)
    return prefix === null
      ? t('health.sources.label.unnamed')
      : t('health.sources.label.apiKey', { prefix })
  }

  /** The name to show for a source. */
  function sourceLabel(source: HealthDataSource): string {
    if (source.provider !== null) {
      return providerLabel(source.provider)
    }
    if (source.kind !== 'client') {
      return t('health.sources.label.manual')
    }
    const app = writerLabel(source)
    return source.origin === null
      ? app
      : t('activities.originViaApp', { origin: source.origin, app })
  }

  /** The name to show for the source with an id, or an empty string until the sources have loaded. */
  function labelOf(dataSourceId: string): string {
    const source = sourcesQuery.data.value?.find(({ id }) => id === dataSourceId)
    // The names of client sources need the API keys too: without them a key's source reads as unnamed.
    if (!source || (source.kind === 'client' && apiKeysQuery.isPending.value)) {
      return ''
    }
    return sourceLabel(source)
  }

  return { sourcesQuery, apiKeysQuery, keyPrefix, sourceLabel, labelOf }
}
