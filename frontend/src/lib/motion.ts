/**
 * The scroll behaviour that honours the viewer's motion preference.
 *
 * @returns `'auto'` (an instant jump) when the viewer asked for reduced motion, else `'smooth'`.
 */
export function scrollBehavior(): ScrollBehavior {
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'
}
