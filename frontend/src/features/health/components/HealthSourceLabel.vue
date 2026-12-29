<script setup lang="ts">
import { computed } from 'vue'

import { PROVIDER_BRANDS } from '@/constants/providerBrands'

/** The name of a health data source, with the provider's logo when it has one. */
const props = defineProps<{
  /** The provider the source belongs to; any other value has no logo. */
  provider: string | null
  /** The source's name. */
  label: string
}>()

const logo = computed(() => PROVIDER_BRANDS.get(props.provider ?? '')?.logo)
</script>

<template>
  <span class="inline-flex min-w-0 items-center gap-1">
    <img v-if="logo" :src="logo" alt="" class="size-4 shrink-0" />
    <span class="min-w-0 break-words" data-testid="source-name">{{ label }}</span>
  </span>
</template>
