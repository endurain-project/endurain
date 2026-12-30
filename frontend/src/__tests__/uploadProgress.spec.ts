import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import UploadProgress from '@/components/UploadProgress.vue'
import i18n from '@/i18n'

function mountAt(percent: number) {
  return mount(UploadProgress, { props: { percent }, global: { plugins: [i18n] } })
}

describe('UploadProgress', () => {
  it('shows how much of the file is sent, and to keep the tab open', () => {
    const view = mountAt(42)

    expect(view.text()).toContain('Uploading…')
    expect(view.text()).toContain('42%')
    expect(view.text()).toContain('Keep this tab open')
    expect(view.get('[role="progressbar"]').attributes('aria-valuenow')).toBe('42')
  })

  it('says the server checks the file once all of it is sent', () => {
    const view = mountAt(100)

    expect(view.text()).toContain('Checking the file…')
    expect(view.text()).not.toContain('Uploading…')
  })

  it('announces the step to screen readers without every percentage', () => {
    expect(mountAt(42).get('[role="status"]').text()).toBe('Uploading…')
  })
})
