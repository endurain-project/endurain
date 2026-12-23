<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import { type ActivityIngestionJob, isTerminalIngestionJob } from '@/features/upload/types'

const props = defineProps<{ job: ActivityIngestionJob }>()

const { t, te } = useI18n()

const total = computed(() => props.job.files_total ?? 0)
const done = computed(() => props.job.files_done ?? 0)
const failed = computed(() => props.job.files_failed ?? 0)
const skipped = computed(() => props.job.files_skipped ?? 0)
/** Manifest rows of multisport groups that could not be placed on a leg. */
const unmatchedRows = computed(() => props.job.rows_unmatched ?? 0)
/** Files that hold no activity, such as the sleep and monitoring data of a Garmin export. */
const leftOut = computed(() => props.job.files_left_out ?? 0)
/** Files that added something: the done files minus those whose content was already stored. */
const imported = computed(() => done.value - skipped.value)
/** The gear and components an export added; a kind with no row in the export is left out. */
const gearCounts = computed(() =>
  [
    {
      key: 'settings.import.job.gear',
      created: props.job.gear_created ?? 0,
      skipped: props.job.gear_skipped ?? 0,
    },
    {
      key: 'settings.import.job.components',
      created: props.job.components_created ?? 0,
      skipped: props.job.components_skipped ?? 0,
    },
  ].filter(({ created, skipped }) => created > 0 || skipped > 0),
)
const failedNames = computed(() => props.job.failed_files ?? [])
/** Failed files the job did not name, because it names only the first ones. */
const unnamedFailures = computed(() => failed.value - failedNames.value.length)
const finished = computed(() => isTerminalIngestionJob(props.job))
const stagingFailed = computed(() => props.job.status === 'failed')
/**
 * The failure text for the job's error code: the one that names the source's own files where there is one, and the
 * generic one for a code the client does not know.
 */
const failureText = computed(() => {
  const code = props.job.error_code
  const key = [
    `settings.import.${props.job.import_source}.failure.${code}`,
    `settings.import.job.failure.${code}`,
  ].find((candidate) => te(candidate))
  return t(key ?? 'settings.import.job.failed')
})
</script>

<template>
  <div role="status" aria-live="polite">
    <p class="text-hint">
      <template v-if="stagingFailed">{{ failureText }}</template>
      <template v-else-if="finished">
        {{ t('settings.import.job.finished', { done: imported, failed, total, count: total }) }}
        <template v-if="skipped > 0">{{
          t('settings.import.job.alreadyPresent', { skipped })
        }}</template>
      </template>
      <template v-else-if="total === 0">{{ t('settings.import.job.preparing') }}</template>
      <template v-else>
        {{ t('settings.import.job.progress', { done: imported, failed, total, count: total }) }}
        <template v-if="skipped > 0">{{
          t('settings.import.job.alreadyPresent', { skipped })
        }}</template>
      </template>
    </p>
    <p v-if="!stagingFailed && leftOut > 0" class="text-hint mt-2">
      {{ t('settings.import.job.leftOut', { count: leftOut }) }}
    </p>
    <p v-for="line in gearCounts" :key="line.key" class="text-hint mt-2">
      {{ t(line.key, { created: line.created, skipped: line.skipped }) }}
    </p>
    <p v-if="finished && !stagingFailed && unmatchedRows > 0" class="text-hint mt-2">
      {{ t('settings.import.job.rowsUnmatched', { count: unmatchedRows }) }}
    </p>
    <template v-if="finished && !stagingFailed && failedNames.length > 0">
      <p class="text-hint mt-2">{{ t('settings.import.job.failedFiles') }}</p>
      <ul class="text-hint list-disc pl-5">
        <li v-for="(name, index) in failedNames" :key="index" class="break-all">{{ name }}</li>
        <li v-if="unnamedFailures > 0" class="list-none">
          {{ t('settings.import.job.failedFilesMore', { count: unnamedFailures }) }}
        </li>
      </ul>
    </template>
  </div>
</template>
