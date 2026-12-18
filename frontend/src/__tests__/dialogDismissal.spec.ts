import { afterEach, describe, expect, it } from 'vitest'

import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { onlineManager } from '@tanstack/vue-query'

import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { FormDialog } from '@/components/ui/form-dialog'

const CLOSE = 'Close dialog'

const mounted: VueWrapper[] = []

afterEach(() => {
  onlineManager.setOnline(true)
  for (const wrapper of mounted.splice(0)) {
    wrapper.unmount()
  }
})

async function mountFormDialog(submitting: boolean) {
  const wrapper = mount(FormDialog, {
    attachTo: document.body,
    props: {
      open: true,
      title: 'Edit',
      submitLabel: 'Save',
      cancelLabel: 'Cancel',
      closeLabel: CLOSE,
      submitting,
    },
  })
  mounted.push(wrapper)
  await flushPromises()
  return wrapper
}

async function mountConfirmDialog(pending: boolean) {
  const wrapper = mount(ConfirmDialog, {
    attachTo: document.body,
    props: {
      open: true,
      title: 'Delete',
      description: 'Sure?',
      confirmLabel: 'Delete',
      cancelLabel: 'Cancel',
      closeLabel: CLOSE,
      pending,
    },
  })
  mounted.push(wrapper)
  await flushPromises()
  return wrapper
}

/** Clicks the dialog's built-in close (X) button, which the portal renders in the body. */
async function clickClose(): Promise<void> {
  const button = document.body.querySelector<HTMLButtonElement>(`button[aria-label="${CLOSE}"]`)
  expect(button).not.toBeNull()
  button?.click()
  await flushPromises()
}

/** The dialog's Cancel button, which the portal renders in the body. */
function cancelButton(): HTMLButtonElement | undefined {
  return [...document.body.querySelectorAll<HTMLButtonElement>('button')].find(
    (button) => button.textContent?.trim() === 'Cancel',
  )
}

/** Presses Escape inside the dialog. */
async function pressEscape(): Promise<void> {
  const dialog = document.body.querySelector<HTMLElement>('[role="dialog"]')
  expect(dialog).not.toBeNull()
  dialog?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
  await flushPromises()
}

describe.each([
  ['FormDialog', mountFormDialog],
  ['ConfirmDialog', mountConfirmDialog],
] as const)('%s dismissal', (_name, mountDialog) => {
  it('closes from the X button when nothing is in flight', async () => {
    const wrapper = await mountDialog(false)

    await clickClose()

    expect(wrapper.emitted('update:open')).toEqual([[false]])
  })

  it('closes from Escape when nothing is in flight', async () => {
    const wrapper = await mountDialog(false)

    await pressEscape()

    expect(wrapper.emitted('update:open')).toEqual([[false]])
  })

  it('stays open from the X button and Escape while a write is in flight', async () => {
    const wrapper = await mountDialog(true)

    await clickClose()
    await pressEscape()

    expect(wrapper.emitted('update:open')).toBeUndefined()
    expect(cancelButton()?.disabled).toBe(true)
  })

  it('closes from the X button and Cancel once the device goes offline, as the write waits for it', async () => {
    const wrapper = await mountDialog(true)

    onlineManager.setOnline(false)
    await flushPromises()

    expect(cancelButton()?.disabled).toBe(false)
    await clickClose()
    expect(wrapper.emitted('update:open')).toEqual([[false]])
  })
})
