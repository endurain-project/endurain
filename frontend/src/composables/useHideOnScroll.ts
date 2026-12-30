import { onScopeDispose, readonly, ref, type Ref } from 'vue'

/** How far the page must scroll one way before that counts, so a jitter changes nothing. */
const SCROLL_THRESHOLD_PX = 10

/**
 * Tells a bar pinned to the edge of the window when to make room for the page: hidden while the
 * page scrolls down, shown when it scrolls back up, and at both ends of the page.
 *
 * @returns A read-only ref that is `true` while the bar should be hidden.
 */
export function useHideOnScroll(): Readonly<Ref<boolean>> {
  const hidden = ref(false)
  let lastY = window.scrollY

  function onScroll(): void {
    const y = window.scrollY
    const end = document.documentElement.scrollHeight - window.innerHeight
    if (y <= 0 || y >= end - 1) {
      hidden.value = false
      lastY = y
    } else if (Math.abs(y - lastY) >= SCROLL_THRESHOLD_PX) {
      hidden.value = y > lastY
      lastY = y
    }
  }

  window.addEventListener('scroll', onScroll, { passive: true })
  onScopeDispose(() => window.removeEventListener('scroll', onScroll))

  return readonly(hidden)
}
