import { useI18n } from 'vue-i18n'

import { hrvStatusKey } from '@/features/health/utils/healthFormat'

/**
 * Localizes the HRV status a data source gives a night.
 *
 * @returns The `hrvStatusLabel` resolver.
 */
export function useHrvStatusLabel() {
  const { t } = useI18n()

  /**
   * Resolves an HRV status to its localized label.
   *
   * @param status - The backend HRV status, or `null`.
   * @returns The label, the status itself when unrecognised, or `null` without one.
   */
  function hrvStatusLabel(status: string | null): string | null {
    if (status === null) return null
    const key = hrvStatusKey(status)
    return key ? t(`health.sleep.${key}`) : status
  }

  return { hrvStatusLabel }
}
