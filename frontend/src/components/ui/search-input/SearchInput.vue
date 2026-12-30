<script setup lang="ts">
import { Search, X } from '@lucide/vue'

import { Input } from '@/components/ui/input'

defineProps<{
  /** Hint shown in the empty field, which also names it. */
  placeholder: string
  /** Accessible name of the button that clears the field. */
  clearLabel: string
}>()

const emit = defineEmits<{
  /** The clear button was pressed; the owner resets the value and any pending search. */
  clear: []
}>()

/** Two-way bound search text. */
const model = defineModel<string>({ required: true })
</script>

<template>
  <div class="relative">
    <Search
      class="absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
      aria-hidden="true"
    />
    <Input
      v-model="model"
      type="search"
      :placeholder="placeholder"
      :aria-label="placeholder"
      class="w-full pl-9 pr-11 lg:pr-9"
    />
    <button
      v-if="model"
      type="button"
      class="absolute right-0 top-1/2 inline-flex size-11 -translate-y-1/2 items-center justify-center rounded-input text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-ring/30 lg:right-1 lg:size-7"
      :aria-label="clearLabel"
      @click="emit('clear')"
    >
      <X class="size-4" aria-hidden="true" />
    </button>
  </div>
</template>
