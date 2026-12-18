<script setup lang="ts">
import { LoaderCircle } from '@lucide/vue'
import { computed } from 'vue'

import type { ButtonVariants } from '@/components/ui/button'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { useIsOnline } from '@/composables/useIsOnline'

/**
 * Generic confirmation dialog for a single destructive (or otherwise
 * irreversible) action. Presentational and i18n-agnostic: every label is a
 * prop, so callers pass their own translated strings — the same convention as
 * `useForm`/validators. The caller holds the target entity and reacts to the
 * single `confirm` event.
 */
const open = defineModel<boolean>('open', { required: true })

const props = withDefaults(
  defineProps<{
    /** Dialog heading. */
    title: string
    /** Body copy explaining the consequence (interpolate the entity name here). */
    description: string
    /** Label for the confirming action button. */
    confirmLabel: string
    /** Label for the dismiss button. */
    cancelLabel: string
    /** Accessible label for the built-in close (X) button. */
    closeLabel: string
    /** Whether the action is in flight; disables both buttons and shows a spinner. */
    pending?: boolean
    /** Button variant for the confirm action; defaults to `destructive`. */
    confirmVariant?: ButtonVariants['variant']
  }>(),
  { pending: false, confirmVariant: 'destructive' },
)

const emit = defineEmits<{
  /** The user confirmed the action. */
  confirm: []
}>()

const online = useIsOnline()

/**
 * Whether closing would cut off a write in flight. Offline, a write waits for the network and
 * carries on without the dialog, so the user can close it.
 */
const closeLocked = computed(() => props.pending && online.value)

/**
 * Applies an open change the dialog asks for (the X button, Escape, a click outside), except a
 * close while the action is in flight, so its outcome lands on the dialog that started it.
 *
 * @param value - Whether the dialog should be open.
 */
function changeOpen(value: boolean): void {
  if (!value && closeLocked.value) {
    return
  }
  open.value = value
}
</script>

<template>
  <Dialog :open="open" @update:open="changeOpen">
    <DialogContent :close-label="closeLabel">
      <DialogHeader>
        <DialogTitle>{{ title }}</DialogTitle>
        <DialogDescription>{{ description }}</DialogDescription>
      </DialogHeader>

      <DialogFooter class="mt-1">
        <Button type="button" variant="ghost" :disabled="closeLocked" @click="open = false">
          {{ cancelLabel }}
        </Button>
        <Button
          type="button"
          :variant="confirmVariant"
          :disabled="pending"
          @click="emit('confirm')"
        >
          <LoaderCircle v-if="pending" class="size-4 animate-spin" aria-hidden="true" />
          <span>{{ confirmLabel }}</span>
        </Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
