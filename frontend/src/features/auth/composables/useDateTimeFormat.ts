import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import { useCurrentUser } from '@/features/auth/composables/useCurrentUser'
import { formatPreferredDate, formatPreferredDateTime, formatPreferredTime } from '@/utils/datetime'

/**
 * Dates and times in the formats the signed-in user chose. A format they left
 * on automatic, and every format for a viewer who is not signed in, follows
 * the active language.
 *
 * @returns The `formatDate`, `formatDateTime` and `formatTime` formatters, and the chosen
 *   `timeFormat` (`null` on automatic).
 */
export function useDateTimeFormat() {
  const { locale } = useI18n()
  const { data: currentUser } = useCurrentUser()

  const timeFormat = computed(() => currentUser.value?.timeFormat ?? null)
  const formats = computed(() => ({
    dateFormat: currentUser.value?.dateFormat ?? null,
    timeFormat: timeFormat.value,
  }))

  /**
   * Formats the date of a timestamp.
   *
   * @param iso - The ISO 8601 timestamp, or a `yyyy-mm-dd` date with `'UTC'` as its zone.
   * @param timeZone - IANA timezone to read the date in; the viewer's own when unset.
   * @returns The date, or an empty string when `iso` is not a valid date.
   */
  function formatDate(iso: string | null | undefined, timeZone?: string | null): string {
    return formatPreferredDate(iso, timeZone, locale.value, formats.value)
  }

  /**
   * Formats the date and the time of day of a timestamp.
   *
   * @param iso - The ISO 8601 timestamp.
   * @param timeZone - IANA timezone to read the clock in; the viewer's own when unset.
   * @returns The date and time, or an empty string when `iso` is not a valid date.
   */
  function formatDateTime(iso: string | null | undefined, timeZone?: string | null): string {
    return formatPreferredDateTime(iso, timeZone, locale.value, formats.value)
  }

  /**
   * Formats the time of day of a timestamp.
   *
   * @param iso - The ISO 8601 timestamp.
   * @param timeZone - IANA timezone to read the clock in; the viewer's own when unset.
   * @returns The time, or an empty string when `iso` is not a valid date.
   */
  function formatTime(iso: string | null | undefined, timeZone?: string | null): string {
    return formatPreferredTime(iso, timeZone, locale.value, formats.value)
  }

  return { formatDate, formatDateTime, formatTime, timeFormat }
}
