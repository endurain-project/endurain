import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { Threshold } from '@/features/training/types'

import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import ThresholdFormDialog from '@/features/training/components/ThresholdFormDialog.vue'

vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))

/** Passthrough stub so the reka-ui portal/focus-trap is skipped and the form renders inline. */
const passthrough = { template: '<div><slot /></div>' }

async function mountDialog(props: Record<string, unknown> = {}) {
  const wrapper = mount(ThresholdFormDialog, {
    props: { open: false, threshold: null, metric: null, units: 'metric', ...props },
    global: {
      plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]],
      stubs: {
        Dialog: passthrough,
        DialogContent: passthrough,
        DialogHeader: passthrough,
        DialogTitle: passthrough,
        DialogDescription: passthrough,
        DialogFooter: passthrough,
      },
    },
  })
  await wrapper.setProps({ open: true })
  return wrapper
}

/** The values of the sport select's options. */
function sportOptions(wrapper: Awaited<ReturnType<typeof mountDialog>>): string[] {
  return wrapper
    .findAll('select')[1]!
    .findAll('option')
    .map((option) => option.element.value)
}

async function chooseMetric(wrapper: Awaited<ReturnType<typeof mountDialog>>, metric: string) {
  await wrapper.findAll('select')[0]!.setValue(metric)
  await flushPromises()
}

describe('ThresholdFormDialog', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('offers the sports each metric allows', async () => {
    const wrapper = await mountDialog()

    expect(sportOptions(wrapper)).toContain('')
    expect(sportOptions(wrapper)).toContain('swim')

    await chooseMetric(wrapper, 'resting_hr')
    expect(wrapper.findAll('select')).toHaveLength(1)

    await chooseMetric(wrapper, 'css')
    expect(sportOptions(wrapper)).toEqual(['swim'])

    await chooseMetric(wrapper, 'threshold_pace')
    expect(sportOptions(wrapper)).toEqual(['run'])

    await chooseMetric(wrapper, 'ftp')
    expect(sportOptions(wrapper)).toEqual(['run', 'bike'])
  })

  it('hints at the critical power only for a running FTP', async () => {
    const hint = i18n.global.t('training.form.criticalPowerHint')
    const wrapper = await mountDialog()

    await chooseMetric(wrapper, 'ftp')
    expect((wrapper.findAll('select')[1]!.element as HTMLSelectElement).value).toBe('run')
    expect(wrapper.text()).toContain(hint)

    await wrapper.findAll('select')[1]!.setValue('bike')
    expect(wrapper.text()).not.toContain(hint)

    await wrapper.findAll('select')[1]!.setValue('run')
    await chooseMetric(wrapper, 'threshold_pace')
    expect(wrapper.text()).not.toContain(hint)
  })

  it('resets the sport when the metric no longer allows it', async () => {
    const wrapper = await mountDialog()

    await chooseMetric(wrapper, 'css')
    expect((wrapper.findAll('select')[1]!.element as HTMLSelectElement).value).toBe('swim')

    await chooseMetric(wrapper, 'threshold_pace')
    expect((wrapper.findAll('select')[1]!.element as HTMLSelectElement).value).toBe('run')
  })

  it('disables the metric and sport when editing', async () => {
    const threshold: Threshold = {
      id: '00000000-0000-4000-8000-000000000003',
      version: 2,
      metric: 'ftp',
      sport: 'bike',
      value: 250,
      effectiveFrom: '2026-03-01',
      source: 'entered',
      activityId: null,
    }
    const wrapper = await mountDialog({ threshold })

    const selects = wrapper.findAll('select')
    expect(selects[0]!.attributes('disabled')).toBeDefined()
    expect(selects[1]!.attributes('disabled')).toBeDefined()
    expect((wrapper.get('input[type="number"]').element as HTMLInputElement).value).toBe('250')
  })

  it('shows an error for a value out of bounds', async () => {
    const wrapper = await mountDialog()

    await wrapper.get('input[type="number"]').setValue('300')

    expect(wrapper.text()).toContain('Enter a value between 30 and 250.')
  })

  it('keeps working when a pace metric is chosen after a number was typed', async () => {
    const wrapper = await mountDialog()

    await wrapper.get('input[type="number"]').setValue('180')
    await chooseMetric(wrapper, 'threshold_pace')

    expect((wrapper.get('input[type="text"]').element as HTMLInputElement).value).toBe('180')
  })

  it("starts a new value on today's date, also when the page has been open since yesterday", async () => {
    vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 2, 1, 23, 0) })
    try {
      const wrapper = await mountDialog()
      await wrapper.setProps({ open: false })
      vi.setSystemTime(new Date(2026, 2, 2, 8, 0))
      await wrapper.setProps({ open: true })

      expect((wrapper.get('input[type="date"]').element as HTMLInputElement).value).toBe(
        '2026-03-02',
      )
    } finally {
      vi.useRealTimers()
    }
  })

  it('sends a pace typed as m:ss in seconds per km', async () => {
    vi.mocked(apiFetch).mockResolvedValue({
      id: '00000000-0000-4000-8000-000000000003',
      user_id: '00000000-0000-4000-8000-000000000007',
      version: 1,
      metric: 'threshold_pace',
      sport: 'run',
      value: 245,
      effective_from: '2026-03-01',
      source: 'entered',
      activity_id: null,
    })
    const wrapper = await mountDialog()

    await chooseMetric(wrapper, 'threshold_pace')
    await wrapper.get('input[type="text"]').setValue('4:05')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(apiFetch).toHaveBeenCalledWith(
      '/training/thresholds',
      expect.objectContaining({ method: 'POST', idempotent: true }),
    )
    const body = JSON.parse(vi.mocked(apiFetch).mock.calls[0]![1]!.body as string)
    expect(body).toMatchObject({ metric: 'threshold_pace', sport: 'run', value: 245 })
  })
})
