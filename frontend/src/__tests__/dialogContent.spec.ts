import { afterEach, describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'

import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'

let wrapper: VueWrapper | undefined

async function mountDialog(contentProps: Record<string, unknown> = {}) {
  wrapper = mount(
    defineComponent({
      render: () =>
        h(Dialog, { open: true }, () =>
          h(DialogContent, { closeLabel: 'Close dialog', ...contentProps }, () => [
            h(DialogTitle, () => 'Title'),
            h(DialogDescription, () => 'Description'),
          ]),
        ),
    }),
    { attachTo: document.body },
  )
  await flushPromises()
}

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  document.body.innerHTML = ''
})

describe('DialogContent', () => {
  it('shows one labelled close button by default', async () => {
    await mountDialog()

    const buttons = document.body.querySelectorAll('button[aria-label="Close dialog"]')
    expect(buttons).toHaveLength(1)
  })

  it('hides the close button when showClose is false', async () => {
    await mountDialog({ showClose: false })

    expect(document.body.querySelector('button[aria-label="Close dialog"]')).toBeNull()
  })
})
