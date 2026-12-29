import { INTEGRATION_LOGOS } from '@/constants/integrationLogos'

/** How a provider is shown: its own name and the square logo beside it. */
export interface ProviderBrand {
  name: string
  logo: string
}

/**
 * The providers this build knows, by the name the server gives them. Only for a nicer label: a provider that
 * is not listed is shown by that name, so a new one needs no entry here.
 */
export const PROVIDER_BRANDS: ReadonlyMap<string, ProviderBrand> = new Map([
  ['garmin', { name: 'Garmin Connect', logo: INTEGRATION_LOGOS.garminApp }],
  ['strava', { name: 'Strava', logo: INTEGRATION_LOGOS.stravaMark }],
])

/**
 * Names a provider for display.
 *
 * @param provider - The provider's name, as the server gives it.
 * @returns Its brand name, or the name as written when this build does not know it.
 */
export function providerLabel(provider: string): string {
  return PROVIDER_BRANDS.get(provider)?.name ?? provider
}
