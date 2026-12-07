import { afterEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'

import i18n from '@/i18n'
import RetrieveRangeDialog from '@/features/integrations/components/RetrieveRangeDialog.vue'
import { rangeDayCount } from '@/features/integrations/utils/dateRange'

/** Passthrough stub so the reka-ui portal/focus-trap is skipped and the form renders inline. */
const passthrough = { template: '<div><slot /></div>' }

const mounted: Array<{ unmount: () => void }> = []

async function mountDialog(maxDays: number) {
  const wrapper = mount(RetrieveRangeDialog, {
    props: { open: false, title: 'Retrieve', pending: false, maxDays },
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

describe('RetrieveRangeDialog', () => {
  afterEach(() => {
    mounted.splice(0).forEach((wrapper) => wrapper.unmount())
  })

  it('sends a "last N days" window of exactly the limit', async () => {
    const wrapper = await mountDialog(31)
    await wrapper.find('#retrieve-days').setValue('31')
    await wrapper.find('form').trigger('submit')

    const [range] = wrapper.emitted('submit')?.[0] ?? []
    expect(range && rangeDayCount(range)).toBe(31)
  })

  it('refuses more days than the limit and says why', async () => {
    const wrapper = await mountDialog(31)
    await wrapper.find('#retrieve-days').setValue('32')

    expect(submitButton(wrapper).attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('Choose a range of up to 31 days.')
    await wrapper.find('form').trigger('submit')
    expect(wrapper.emitted('submit')).toBeUndefined()
  })

  it('refuses a date range longer than the limit and says why', async () => {
    const wrapper = await mountDialog(31)
    await wrapper.findAll('button[type="button"]')[1]?.trigger('click')
    await wrapper.find('#retrieve-start').setValue('2026-01-01')
    await wrapper.find('#retrieve-end').setValue('2026-02-01')

    expect(submitButton(wrapper).attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('Choose a range of up to 31 days.')

    await wrapper.find('#retrieve-end').setValue('2026-01-31')
    expect(submitButton(wrapper).attributes('disabled')).toBeUndefined()
    expect(wrapper.text()).not.toContain('Choose a range of up to 31 days.')
  })
})
