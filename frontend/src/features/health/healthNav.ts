/**
 * Health sidebar zone config — the single source of truth for the health
 * sub-navigation, mirroring `settingsNav.ts`.
 */

import {
  AudioWaveform,
  Cable,
  Droplet,
  Footprints,
  HeartPulse,
  LayoutDashboard,
  Moon,
  Scale,
  Toilet,
  Utensils,
} from '@lucide/vue'

import type { SectionNavZone } from '@/components/SectionNav.vue'

/** The health sidebar zones, in display order. */
export const HEALTH_ZONES: readonly SectionNavZone[] = [
  { name: 'health-dashboard', labelKey: 'health.nav.dashboard', icon: LayoutDashboard },
  { name: 'health-sleep', labelKey: 'health.nav.sleep', icon: Moon },
  { name: 'health-rhr', labelKey: 'health.nav.rhr', icon: HeartPulse },
  { name: 'health-hrv', labelKey: 'health.nav.hrv', icon: AudioWaveform },
  { name: 'health-steps', labelKey: 'health.nav.steps', icon: Footprints },
  { name: 'health-weight', labelKey: 'health.nav.weight', icon: Scale },
  { name: 'health-fasting', labelKey: 'health.nav.fasting', icon: Utensils },
  { name: 'health-water', labelKey: 'health.nav.water', icon: Droplet },
  { name: 'health-poop', labelKey: 'health.nav.poop', icon: Toilet },
  { name: 'health-sources', labelKey: 'health.nav.sources', icon: Cable },
]
