/**
 * Training sidebar zone config — the single source of truth for the training
 * sub-navigation, mirroring `healthNav.ts`.
 */

import { ChartLine, Gauge, LayoutDashboard, Layers } from '@lucide/vue'

import type { SectionNavZone } from '@/components/SectionNav.vue'

/** The training sidebar zones, in display order. */
export const TRAINING_ZONES: readonly SectionNavZone[] = [
  { name: 'training-dashboard', labelKey: 'training.nav.dashboard', icon: LayoutDashboard },
  { name: 'training-load', labelKey: 'training.nav.load', icon: ChartLine },
  { name: 'training-thresholds', labelKey: 'training.nav.thresholds', icon: Gauge },
  { name: 'training-zones', labelKey: 'training.nav.zones', icon: Layers },
]
