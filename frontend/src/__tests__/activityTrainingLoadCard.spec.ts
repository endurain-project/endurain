import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import type { ActivityTrainingLoad } from '@/features/training/types'

import i18n from '@/i18n'
import ActivityTrainingLoadCard from '@/features/training/components/ActivityTrainingLoadCard.vue'

const router = createRouter({
  history: createMemoryHistory(),
  routes: [
    {
      path: '/training/thresholds',
      name: 'training-thresholds',
      component: { template: '<div />' },
    },
  ],
})

const base: ActivityTrainingLoad = {
  activityId: 'a',
  detailLocked: false,
  load: null,
  intensityFactor: null,
  method: null,
  threshold: null,
  missingThresholds: [],
}

const measured = ['power', 'swim', 'pace', 'heart_rate'] as const

const estimates = [
  ['rpe', 'Perceived exertion'],
  ['usual', 'Usual for the sport'],
  ['assumed', 'Approximate value'],
] as const

function mountCard(load: Partial<ActivityTrainingLoad>, units: 'metric' | 'imperial' = 'metric') {
  return mount(ActivityTrainingLoadCard, {
    props: { load: { ...base, ...load }, units },
    global: { plugins: [i18n, router] },
  })
}

describe('ActivityTrainingLoadCard', () => {
  it('shows the load, the factor, the method and the threshold it came from', () => {
    const text = mountCard({
      load: 72.5,
      intensityFactor: 0.85,
      method: 'power',
      threshold: { metric: 'ftp', value: 250, source: 'entered' },
    }).text()

    expect(text).toContain('72.5')
    expect(text).toContain('0.85')
    expect(text).toContain('Power')
    expect(text).toContain('From FTP 250 W, entered')
  })

  it('says what a load of 100 stands for', () => {
    expect(mountCard({ load: 60 }).text()).toContain('100 is one hour at your threshold')
    expect(mountCard({ missingThresholds: ['ftp'] }).text()).not.toContain('100 is one hour')
  })

  it('shows a placeholder with the message when the load is not served', () => {
    const wrapper = mount(ActivityTrainingLoadCard, {
      props: { load: base, units: 'metric', lockedMessage: 'No detail here.' },
      global: { plugins: [i18n, router] },
    })

    expect(wrapper.get('h2').text()).toBe(i18n.global.t('training.load.activityTitle'))
    expect(wrapper.get('[data-testid="detail-locked"]').text()).toBe('No detail here.')
  })

  it.each(measured)('does not call a %s load an estimate', (method) => {
    const wrapper = mountCard({ load: 60, method })

    expect(wrapper.find('[data-testid="training-load-estimate"]').exists()).toBe(false)
  })

  it('formats a pace threshold in the viewer units', () => {
    const load = {
      load: 60,
      method: 'pace' as const,
      threshold: { metric: 'threshold_pace' as const, value: 300, source: 'measured' as const },
    }

    expect(mountCard(load, 'metric').text()).toContain('From threshold pace 5:00 min/km, measured')
    expect(mountCard(load, 'imperial').text()).toContain('min/mi')
  })

  it('shows a threshold heart rate to the whole beat', () => {
    const text = mountCard({
      load: 60,
      method: 'heart_rate',
      threshold: { metric: 'threshold_hr', value: 165.3, source: 'detected' },
    }).text()

    expect(text).toContain('From threshold heart rate 165 bpm, detected from your activities')
  })

  it('says when the threshold was detected from the activities', () => {
    const text = mountCard({
      load: 80,
      method: 'heart_rate',
      threshold: { metric: 'threshold_hr', value: 172, source: 'detected' },
    }).text()

    expect(text).toContain('From threshold heart rate 172 bpm, detected from your activities')
  })

  it('names the missing thresholds and links to the thresholds page when there is no load', () => {
    const wrapper = mountCard({ missingThresholds: ['threshold_pace', 'threshold_hr'] })

    expect(wrapper.find('[data-testid="training-load-missing"]').text()).toContain(
      'threshold pace, threshold heart rate',
    )
    expect(wrapper.find('a').attributes('href')).toBe('/training/thresholds')
  })

  it('shows an estimated load with its method and the thresholds that would measure it', () => {
    const wrapper = mountCard({ load: 48, method: 'usual', missingThresholds: ['ftp'] })

    expect(wrapper.text()).toContain('48')
    expect(wrapper.text()).toContain('Usual for the sport')
    expect(wrapper.find('[data-testid="training-load-missing"]').text()).toContain(
      'This load is an estimate. Add a value for FTP',
    )
    expect(wrapper.find('a').attributes('href')).toBe('/training/thresholds')
    expect(wrapper.find('[data-testid="training-load-threshold"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="training-load-estimate"]').exists()).toBe(false)
  })

  it.each(estimates)('says a %s load is an estimate, with no link', (method, label) => {
    const wrapper = mountCard({ load: 20, method })

    expect(wrapper.text()).toContain(label)
    expect(wrapper.find('[data-testid="training-load-estimate"]').text()).toBe(
      'This load is an estimate.',
    )
    expect(wrapper.find('[data-testid="training-load-missing"]').exists()).toBe(false)
    expect(wrapper.find('a').exists()).toBe(false)
  })

  it('renders nothing without a load or missing thresholds', () => {
    expect(mountCard({}).find('[data-testid="activity-training-load"]').exists()).toBe(false)
  })

  it('shows a multisport sum without a method, a factor or a threshold', () => {
    const wrapper = mountCard({ load: 140 })

    expect(wrapper.text()).toContain('140')
    expect(wrapper.text()).not.toContain('Based on')
    expect(wrapper.text()).not.toContain('Intensity factor')
    expect(wrapper.find('[data-testid="training-load-threshold"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="training-load-estimate"]').exists()).toBe(false)
  })
})
