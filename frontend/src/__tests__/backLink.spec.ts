import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'

import BackLink from '@/components/BackLink.vue'

async function mountLink(props: { previous?: boolean }) {
  const page = { template: '<div />' }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: page },
      { path: '/list', name: 'list', component: page },
    ],
  })
  await router.push('/')
  const wrapper = mount(BackLink, {
    props: { to: { name: 'list' }, label: 'Back', ...props },
    global: { plugins: [router] },
  })
  return { wrapper, router }
}

describe('BackLink', () => {
  afterEach(() => {
    window.history.replaceState(null, '')
  })

  it('links to the page it names', async () => {
    const { wrapper } = await mountLink({})

    expect(wrapper.get('a').attributes('href')).toBe('/list')
    expect(wrapper.text()).toBe('Back')
  })

  it('returns to the previous page of Endurain', async () => {
    window.history.replaceState({ back: '/search?q=run' }, '')
    const { wrapper, router } = await mountLink({ previous: true })
    const back = vi.spyOn(router, 'back')

    await wrapper.get('button').trigger('click')

    expect(back).toHaveBeenCalledOnce()
  })

  it('opens the given page when Endurain was opened on this one', async () => {
    window.history.replaceState({ back: null }, '')
    const { wrapper, router } = await mountLink({ previous: true })
    const back = vi.spyOn(router, 'back')

    await wrapper.get('button').trigger('click')
    await flushPromises()

    expect(back).not.toHaveBeenCalled()
    expect(router.currentRoute.value.name).toBe('list')
  })
})
