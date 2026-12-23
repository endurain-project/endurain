<script setup lang="ts">
import { Pencil, Trash2 } from '@lucide/vue'

import { Button } from '@/components/ui/button'

/** The edit and delete buttons of one health record. */
defineProps<{
  /** Whether the record can be edited: only the ones the user entered in Endurain can. */
  editable: boolean
  /** Accessible label of the edit button. */
  editLabel: string
  /** Accessible label of the delete button. */
  deleteLabel: string
}>()
const emit = defineEmits<{ edit: []; delete: [] }>()
</script>

<template>
  <div class="flex shrink-0 items-center gap-1">
    <Button
      v-if="editable"
      variant="ghost"
      size="icon-sm"
      :aria-label="editLabel"
      @click="emit('edit')"
    >
      <Pencil class="size-4" aria-hidden="true" />
    </Button>
    <Button
      variant="ghostDestructive"
      size="icon-sm"
      :aria-label="deleteLabel"
      @click="emit('delete')"
    >
      <Trash2 class="size-4" aria-hidden="true" />
    </Button>
  </div>
</template>
