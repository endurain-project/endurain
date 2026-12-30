import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import { useTrackedUpload } from '@/composables/useTrackedUpload'

/** Mounts a page that uses an upload, as the user opening it. */
function openPage(name = 'archive') {
  let upload!: ReturnType<typeof useTrackedUpload>
  const page = mount(
    defineComponent({
      setup() {
        upload = useTrackedUpload(name)
        return () => h('div')
      },
    }),
  )
  return { page, upload }
}

/** Starts an upload the test reports the progress of and ends. */
function start(upload: ReturnType<typeof useTrackedUpload>) {
  let report!: (percent: number) => void
  let finish!: (result: string) => void
  let fail!: (error: Error) => void
  const result = upload.track((onProgress) => {
    report = onProgress
    return new Promise<string>((resolve, reject) => {
      finish = resolve
      fail = reject
    })
  })
  return { result, report, finish, fail }
}

/** Whether the browser would ask before it closes the tab. */
function asksBeforeClosing(): boolean {
  const event = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(event)
  return event.defaultPrevented
}

describe('useTrackedUpload', () => {
  it('has the percentage sent from the start to the end of the upload', async () => {
    const { page, upload } = openPage()
    expect(upload.percent.value).toBeNull()

    const { result, report, finish } = start(upload)
    expect(upload.percent.value).toBe(0)
    report(42)
    expect(upload.percent.value).toBe(42)

    finish('job')
    await expect(result).resolves.toBe('job')
    expect(upload.percent.value).toBeNull()
    page.unmount()
  })

  it('still shows an upload when the user comes back to the page', async () => {
    const first = openPage()
    const { result, report, finish } = start(first.upload)
    first.page.unmount()
    report(60)

    const second = openPage()
    const other = openPage('other')
    expect(second.upload.percent.value).toBe(60)
    expect(other.upload.percent.value).toBeNull()

    finish('job')
    await result
    second.page.unmount()
    other.page.unmount()
  })

  it('asks before the tab closes while any upload runs, and no longer once all ended', async () => {
    const { page, upload } = openPage()
    const other = openPage('other')
    expect(asksBeforeClosing()).toBe(false)

    const one = start(upload)
    const two = start(other.upload)
    one.finish('job')
    await one.result
    expect(asksBeforeClosing()).toBe(true)

    two.fail(new Error('offline'))
    await expect(two.result).rejects.toThrow('offline')
    await flushPromises()
    expect(other.upload.percent.value).toBeNull()
    expect(asksBeforeClosing()).toBe(false)
    page.unmount()
    other.page.unmount()
  })
})
