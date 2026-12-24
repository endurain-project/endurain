import { describe, expect, it } from 'vitest'

import { mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'

import i18n from '@/i18n'
import SectionNav from '@/components/SectionNav.vue'
import { TRAINING_ZONES } from '@/features/training/trainingNav'

/** A router with the training zones, each a blank view. */
function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: TRAINING_ZONES.map((zone) => ({
      path: `/training/${zone.name.replace('training-', '')}`,
      name: zone.name,
      component: { template: '<div />' },
    })),
  })
}

async function mountNav(path: string) {
  const router = makeRouter()
  await router.push(path)
  return mount(SectionNav, {
    props: { zones: TRAINING_ZONES, label: 'Training sections' },
    global: { plugins: [i18n, router] },
  })
}

describe('SectionNav', () => {
  it('lists every zone in order, named by its label', async () => {
    const wrapper = await mountNav('/training/dashboard')

    const nav = wrapper.get('nav')
    expect(nav.attributes('aria-label')).toBe('Training sections')
    expect(nav.findAll('a').map((link) => [link.attributes('href'), link.text()])).toEqual([
      ['/training/dashboard', 'Dashboard'],
      ['/training/load', 'Training load'],
      ['/training/thresholds', 'Thresholds'],
      ['/training/zones', 'Zones'],
    ])
  })

  it('marks the zone owning the current route as the current page', async () => {
    const wrapper = await mountNav('/training/zones')

    const current = wrapper.get('nav').findAll('a[aria-current="page"]')
    expect(current.map((link) => link.text())).toEqual(['Zones'])
  })
})
