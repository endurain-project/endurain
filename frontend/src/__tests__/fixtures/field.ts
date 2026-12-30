import type { DOMWrapper, VueWrapper } from '@vue/test-utils'

/**
 * Finds the control of a form field by its label, as a user does.
 *
 * @param wrapper - The mounted component.
 * @param label - The visible label text.
 * @returns The labelled control, or `undefined` when no field has the label.
 */
export function fieldByLabel(
  wrapper: VueWrapper,
  label: string,
): DOMWrapper<HTMLInputElement> | undefined {
  const id = wrapper
    .findAll('label')
    .find((element) => element.text() === label)
    ?.attributes('for')
  return id === undefined ? undefined : wrapper.find<HTMLInputElement>(`#${CSS.escape(id)}`)
}
