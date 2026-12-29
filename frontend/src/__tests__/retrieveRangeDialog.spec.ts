import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { mount } from '@vue/test-utils'

import i18n from '@/i18n'
import RetrieveRangeDialog from '@/features/integrations/components/RetrieveRangeDialog.vue'

vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref(null) }),
}))

/** Passthrough stub so the reka-ui portal/focus-trap is skipped and the form renders inline. */
const passthrough = { template: '<div><slot /></div>' }

const mounted: Array<{ unmount: () => void }> = []

async function mountDialog() {
  const wrapper = mount(RetrieveRangeDialog, {
    props: { open: false, title: 'Retrieve', pending: false },
    global: {
      plugins: [i18n],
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
  mounted.push(wrapper)
  await wrapper.setProps({ open: true })
  return wrapper
}

type Wrapper = Awaited<ReturnType<typeof mountDialog>>

function submitButton(wrapper: Wrapper) {
  return wrapper.find('button[type="submit"]')
}

const FLOOR_MESSAGE = 'Choose a start date on or after Jan 1, 2000.'

async function pickRange(wrapper: Wrapper, start: string, end: string) {
  await wrapper.findAll('button[type="button"]')[1]?.trigger('click')
  await wrapper.find('#retrieve-start').setValue(start)
  await wrapper.find('#retrieve-end').setValue(end)
}

describe('RetrieveRangeDialog', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date(2026, 5, 15, 12, 0, 0))
  })

  afterEach(() => {
    mounted.splice(0).forEach((wrapper) => wrapper.unmount())
    vi.useRealTimers()
  })

  it('accepts a multi-year date range', async () => {
    const wrapper = await mountDialog()
    await pickRange(wrapper, '2020-01-01', '2026-06-15')

    expect(submitButton(wrapper).attributes('disabled')).toBeUndefined()
    await wrapper.find('form').trigger('submit')
    expect(wrapper.emitted('submit')?.[0]).toEqual([
      { startDate: '2020-01-01', endDate: '2026-06-15' },
    ])
  })

  it('accepts a start on the earliest allowed day', async () => {
    const wrapper = await mountDialog()
    await pickRange(wrapper, '2000-01-01', '2000-01-31')

    expect(submitButton(wrapper).attributes('disabled')).toBeUndefined()
    expect(wrapper.find('#retrieve-start').attributes('min')).toBe('2000-01-01')
  })

  it('refuses a start before the earliest day and says why', async () => {
    const wrapper = await mountDialog()
    await pickRange(wrapper, '1999-12-31', '2026-06-15')

    expect(submitButton(wrapper).attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain(FLOOR_MESSAGE)
    await wrapper.find('form').trigger('submit')
    expect(wrapper.emitted('submit')).toBeUndefined()
  })

  it('refuses an end date in the future', async () => {
    const wrapper = await mountDialog()
    await pickRange(wrapper, '2026-06-01', '2026-06-16')

    expect(submitButton(wrapper).attributes('disabled')).toBeDefined()
    await wrapper.find('form').trigger('submit')
    expect(wrapper.emitted('submit')).toBeUndefined()
  })

  it('sends a "last N days" window reaching back to the earliest day', async () => {
    const wrapper = await mountDialog()
    // 2000-01-01 to 2026-06-15 inclusive.
    const maxDays = 9663
    expect(wrapper.find('#retrieve-days').attributes('max')).toBe(String(maxDays))
    await wrapper.find('#retrieve-days').setValue(String(maxDays))
    await wrapper.find('form').trigger('submit')

    expect(wrapper.emitted('submit')?.[0]).toEqual([
      { startDate: '2000-01-01', endDate: '2026-06-15' },
    ])
  })

  it('refuses a "last N days" window that starts before the earliest day', async () => {
    const wrapper = await mountDialog()
    await wrapper.find('#retrieve-days').setValue('9664')

    expect(submitButton(wrapper).attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain(FLOOR_MESSAGE)
    await wrapper.find('form').trigger('submit')
    expect(wrapper.emitted('submit')).toBeUndefined()
  })
})
