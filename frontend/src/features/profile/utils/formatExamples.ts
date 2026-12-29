import type { Schemas } from '@/types'

import { formatPreferredDate, formatPreferredTime } from '@/utils/datetime'

/** The moment the examples show; its day cannot be read as a month. */
const EXAMPLE = '2026-12-28T14:30:00Z'

/**
 * A date written in a format, to show what choosing it does.
 *
 * @param dateFormat - The date format.
 * @param locale - BCP-47 locale tag of the active language.
 * @returns The example, e.g. `28/12/2026`.
 */
export function dateFormatExample(dateFormat: Schemas['DateFormat'], locale: string): string {
  return formatPreferredDate(EXAMPLE, 'UTC', locale, { dateFormat, timeFormat: null })
}

/**
 * A time of day written in a format, to show what choosing it does.
 *
 * @param timeFormat - The time format.
 * @param locale - BCP-47 locale tag of the active language.
 * @returns The example, e.g. `14:30`.
 */
export function timeFormatExample(timeFormat: Schemas['TimeFormat'], locale: string): string {
  return formatPreferredTime(EXAMPLE, 'UTC', locale, { dateFormat: null, timeFormat })
}
