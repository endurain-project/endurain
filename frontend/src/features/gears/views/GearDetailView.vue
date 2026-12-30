<script setup lang="ts">
import { computed, ref, shallowRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { LoaderCircle, Pencil, Trash2 } from '@lucide/vue'

import type { Gear } from '@/features/gears/types'

import BackLink from '@/components/BackLink.vue'
import GearActivitiesPanel from '@/features/gears/components/GearActivitiesPanel.vue'
import GearComponentsPanel from '@/features/gears/components/GearComponentsPanel.vue'
import GearFormDialog from '@/features/gears/components/GearFormDialog.vue'
import GearInfoCard from '@/features/gears/components/GearInfoCard.vue'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import GearDeleteDialog from '@/features/gears/components/GearDeleteDialog.vue'
import { EmptyState } from '@/components/ui/empty-state'
import { ErrorState } from '@/components/ui/error-state'
import { PageHeader } from '@/components/ui/page-header'
import { Skeleton } from '@/components/ui/skeleton'
import { useCurrentUser } from '@/features/auth/composables/useCurrentUser'
import { useToasts } from '@/composables/useToasts'
import { deleteGearErrorKey } from '@/features/gears/services/gears'
import { isUuid } from '@/utils/validation'
import { presentGearType } from '@/features/gears/utils/gearType'
import { useGearComponentsQuery } from '@/features/gears/composables/useGearComponents'
import { useDeleteGearMutation, useGearQuery } from '@/features/gears/composables/useGears'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const toasts = useToasts()
const { data: currentUser } = useCurrentUser()

const units = computed(() => currentUser.value?.units ?? 'metric')
const currency = computed(() => currentUser.value?.currency ?? 'euro')

const gearId = computed(() => {
  const raw = route.params.id
  return typeof raw === 'string' && isUuid(raw) ? raw.toLowerCase() : null
})

// `isLoading` (not `isPending`) so a malformed id, whose query never runs, shows not-found instead of the skeleton.
const { data: gear, isLoading, isError, refetch } = useGearQuery(gearId)
// The components panel loads the same query, so this reuses its cached result.
const componentsQuery = useGearComponentsQuery(gearId)

const typeLabel = computed(() =>
  gear.value ? t(presentGearType(gear.value.gearType).labelKey) : '',
)

// Edit dialog reuses the shared form; the detail is a superset of `Gear`.
const isFormOpen = ref(false)
/** The gear as it was when the form was opened, so a save is checked against the copy the form shows. */
const editingGear = shallowRef<Gear | null>(null)

function openEdit(): void {
  editingGear.value = gear.value ?? null
  isFormOpen.value = true
}

function onFormSuccess(message: string): void {
  toasts.success(message)
}

function onFormError(message: string): void {
  toasts.error(message)
}

// Delete dialog; on success navigate back to the list.
const isDeleteOpen = ref(false)
const deleteMutation = useDeleteGearMutation()

function openDelete(): void {
  isDeleteOpen.value = true
}

function confirmDelete(): void {
  const target = gear.value
  if (!target) {
    return
  }
  deleteMutation.mutate(
    { id: target.id, version: target.version },
    {
      onSuccess: () => {
        toasts.success(t('gears.delete.success'))
        void router.push({ name: 'settings-gears' })
      },
      onError: (error) => toasts.error(t(deleteGearErrorKey(error))),
    },
  )
  isDeleteOpen.value = false
}
</script>

<template>
  <section class="flex flex-col gap-3">
    <BackLink :to="{ name: 'settings-gears' }" :label="t('gears.detail.back')" />

    <!-- Loading: mirror the page header + the three-column layout (gear info,
         components list, activities list) so the placeholder matches the load. -->
    <template v-if="isLoading">
      <header class="flex flex-col gap-1" aria-busy="true">
        <Skeleton class="h-7 w-48" />
        <Skeleton class="h-4 w-24" />
      </header>
      <div class="grid gap-3 lg:grid-cols-12 lg:items-start" aria-busy="true">
        <!-- Gear info -->
        <Card padding="none" class="divide-y divide-border overflow-hidden lg:col-span-4">
          <div class="px-4 py-3">
            <Skeleton class="h-5 w-28" />
          </div>
          <div class="flex flex-col gap-3 px-4 py-3">
            <Skeleton class="h-6 w-32 rounded-full" />
            <div class="flex flex-wrap gap-3">
              <Skeleton class="h-16 w-24 rounded-input" />
              <Skeleton class="h-16 w-24 rounded-input" />
              <Skeleton class="h-16 w-24 rounded-input" />
            </div>
            <div class="flex flex-col gap-3">
              <div v-for="n in 3" :key="n" class="space-y-1">
                <Skeleton class="h-3 w-16" />
                <Skeleton class="h-4 w-28" />
              </div>
            </div>
          </div>
        </Card>

        <!-- Components list -->
        <Card padding="none" class="divide-y divide-border overflow-hidden lg:col-span-4">
          <div class="px-4 py-3">
            <Skeleton class="h-5 w-32" />
          </div>
          <div class="divide-y divide-border">
            <div v-for="n in 3" :key="n" class="space-y-2 px-4 py-3">
              <Skeleton class="h-4 w-1/3" />
              <Skeleton class="h-3 w-1/5" />
              <Skeleton class="h-1.5 w-full" />
            </div>
          </div>
        </Card>

        <!-- Activities list -->
        <Card padding="none" class="divide-y divide-border overflow-hidden lg:col-span-4">
          <div class="px-4 py-3">
            <Skeleton class="h-5 w-28" />
          </div>
          <div class="divide-y divide-border">
            <div v-for="n in 5" :key="n" class="flex items-center justify-between gap-3 px-4 py-3">
              <Skeleton class="h-4 w-1/3" />
              <Skeleton class="h-3 w-20" />
            </div>
          </div>
        </Card>
      </div>
    </template>

    <!-- Error -->
    <Card v-else-if="isError" padding="none">
      <ErrorState
        :title="t('gears.error.title')"
        :description="t('gears.error.description')"
        :retry-label="t('gears.error.retry')"
        @retry="refetch()"
      />
    </Card>

    <!-- Not found -->
    <Card v-else-if="!gear" padding="none">
      <EmptyState
        :title="t('gears.detail.notFoundTitle')"
        :description="t('gears.detail.notFoundDescription')"
      >
        <template #action>
          <Button variant="outline" @click="router.push({ name: 'settings-gears' })">
            {{ t('gears.detail.back') }}
          </Button>
        </template>
      </EmptyState>
    </Card>

    <!-- Content -->
    <template v-else>
      <PageHeader :title="gear.nickname" :description="typeLabel">
        <template #actions>
          <Button variant="outline" :disabled="deleteMutation.isPending.value" @click="openEdit">
            <Pencil class="size-4" aria-hidden="true" />
            {{ t('gears.actions.edit') }}
          </Button>
          <Button
            variant="destructive"
            :disabled="deleteMutation.isPending.value"
            @click="openDelete"
          >
            <LoaderCircle
              v-if="deleteMutation.isPending.value"
              class="size-4 animate-spin"
              aria-hidden="true"
            />
            <Trash2 v-else class="size-4" aria-hidden="true" />
            {{ t('gears.actions.delete') }}
          </Button>
        </template>
      </PageHeader>
      <!-- Layout: a single stacked column on mobile, a three-column row
           (gear info | components | activities) from lg up. -->
      <div class="grid gap-3 lg:grid-cols-12 lg:items-start">
        <GearInfoCard class="lg:col-span-4" :gear="gear" :units="units" :currency="currency" />
        <GearComponentsPanel
          class="lg:col-span-4"
          :gear="gear"
          :units="units"
          :currency="currency"
        />
        <GearActivitiesPanel class="lg:col-span-4" :gear-id="gear.id" />
      </div>

      <GearFormDialog
        v-model:open="isFormOpen"
        :gear="editingGear"
        :units="units"
        :currency="currency"
        @success="onFormSuccess"
        @error="onFormError"
      />
      <GearDeleteDialog
        v-model:open="isDeleteOpen"
        :gear="gear"
        :component-count="componentsQuery.data.value?.length"
        :pending="deleteMutation.isPending.value"
        @confirm="confirmDelete"
      />
    </template>
  </section>
</template>
