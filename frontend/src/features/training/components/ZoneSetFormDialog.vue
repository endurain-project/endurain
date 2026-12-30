<script setup lang="ts">
import { computed, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Plus, Trash2 } from '@lucide/vue'

import type {
  EffectiveZones,
  ThresholdMetric,
  TrainingSport,
  ZoneKind,
  ZoneMethod,
  ZoneSet,
} from '@/features/training/types'
import type { Schemas } from '@/types'

import { Button } from '@/components/ui/button'
import { FormDialog } from '@/components/ui/form-dialog'
import { FormField } from '@/components/ui/form-field'
import { Select } from '@/components/ui/select'
import { inputFieldClass } from '@/components/ui/input/fieldClasses'
import { useForm } from '@/composables/useForm'
import { applyServerFieldErrors } from '@/services/fieldErrors'
import { isStaleWrite } from '@/services/ifMatch'
import { isProblem } from '@/services/problems'
import { toNumberOrNull } from '@/utils/number'
import ZoneRangeList from '@/features/training/components/ZoneRangeList.vue'
import {
  ALLOWED_SPORTS_BY_METHOD,
  DESCENDING_METHODS,
  EDGE_BOUNDS,
  MAX_EDGES,
  METHODS_BY_KIND,
  MIN_EDGES,
  THRESHOLD_METRICS,
} from '@/features/training/constants'
import { useEffectiveThresholdsQuery } from '@/features/training/composables/useThresholds'
import {
  useCreateZoneSetMutation,
  useReplaceZoneSetMutation,
} from '@/features/training/composables/useZones'
import { unresolvedZonesKey } from '@/features/training/utils/zoneFormat'
import {
  absoluteEdges,
  checkEdges,
  matchPreset,
  presetsFor,
  wholeEdges,
  zoneLabel,
} from '@/features/training/utils/zoneEdges'

const open = defineModel<boolean>('open', { required: true })

const props = defineProps<{
  /** What the zones divide. */
  kind: ZoneKind
  /** The sport the zones are for, `null` for all sports. */
  sport: TrainingSport | null
  /** The saved set of this kind and sport being replaced, or `null` when saving the first one. */
  zoneSet: ZoneSet | null
  /** The zones in force, which a first set starts from; `null` when none apply. */
  current: EffectiveZones | null
  /** The viewer's measurement system, used for the pace preview. */
  units: Schemas['Units']
}>()

const emit = defineEmits<{
  success: [message: string]
  error: [message: string]
}>()

const { t } = useI18n()

const createMutation = useCreateZoneSetMutation()
const replaceMutation = useReplaceZoneSetMutation()

/** Form shape: every edge is typed text (a number input yields a number) and is parsed at submit. */
interface ZoneFormValues {
  method: ZoneMethod
  edges: (string | number)[]
}

const FORM_KEYS = ['method', 'edges'] as const

/** The preset select's value while the edges match no preset. */
const CUSTOM_PRESET = 'custom'

const isEditing = computed(() => props.zoneSet !== null)
const kindName = computed(() => t(`training.zones.kind.${props.kind}.name`))
const sportName = computed(() =>
  props.sport ? t(`training.sports.${props.sport}`) : t('training.allSports'),
)

/** The methods of the kind that the sport allows. */
const methodOptions = computed(() =>
  METHODS_BY_KIND[props.kind].filter((method) =>
    ALLOWED_SPORTS_BY_METHOD[method].includes(props.sport),
  ),
)

const { values, errors, isSubmitting, handleSubmit, reset, setErrors } = useForm<ZoneFormValues>({
  initialValues: { method: 'percent_max_hr', edges: [] },
  onSubmit: submitForm,
})

const parsedEdges = computed(() => values.edges.map((edge) => toNumberOrNull(edge)))
const issue = computed(() => checkEdges(values.method, parsedEdges.value))
const isDescending = computed(() => DESCENDING_METHODS.includes(values.method))
const presets = computed(() => presetsFor(values.method, props.sport))

/** The preset the typed edges are exactly, `null` for custom edges. */
const matchedPreset = computed(() => {
  const edges = wholeEdges(parsedEdges.value)
  return edges === null ? null : matchPreset(values.method, edges)
})

/** The preset select's value, read from the edges; picking a preset fills them. */
const presetChoice = computed<string>({
  get: () => matchedPreset.value?.id ?? CUSTOM_PRESET,
  set: (id) => {
    const picked = presets.value.find((candidate) => candidate.id === id)
    if (picked) {
      values.edges = picked.edges.map(String)
    }
  },
})

/** Explains why the typed edges are refused, or why the server refused them; incomplete shows nothing. */
const edgesError = computed(() => {
  if (issue.value === 'whole' || issue.value === 'bounds') {
    const [min, max] = EDGE_BOUNDS[values.method]
    return t('training.zones.form.edgesBounds', { min, max })
  }
  if (issue.value === 'increasing') {
    return t('training.zones.form.edgesIncreasing')
  }
  if (issue.value === 'decreasing') {
    return t('training.zones.form.edgesDecreasing')
  }
  return errors.value.edges
})

const edgesHint = computed(() => {
  const order = isDescending.value
    ? t('training.zones.form.edgesDecreasingHint')
    : t('training.zones.form.edgesIncreasingHint')
  const count = t('training.zones.form.edgesCount', {
    edges: values.edges.length,
    zones: values.edges.length + 1,
  })
  return `${order} ${count}`
})

const methodHint = computed(() =>
  values.method === 'percent_hrr' ? t('training.zones.form.hrrHint') : undefined,
)

// The preview reads the thresholds in force for the sport, the same ones the backend applies.
const thresholdsQuery = useEffectiveThresholdsQuery(() => props.sport)

/** The threshold values by metric, `null` where none is known. */
const anchors = computed(() => {
  const data = thresholdsQuery.data.value
  const known: Partial<Record<ThresholdMetric, number | null>> = {}
  for (const metric of THRESHOLD_METRICS) {
    known[metric] = data?.[metric]?.value ?? null
  }
  return known
})

/** The typed edges in bpm, watts or metres per second; `null` until valid and every anchor is known. */
const previewEdges = computed(() => {
  const edges = wholeEdges(parsedEdges.value)
  return edges !== null && issue.value === null
    ? absoluteEdges(values.method, edges, anchors.value)
    : null
})

/** Whether the preview can say something: the edges are valid and the thresholds have loaded. */
const showsPreview = computed(
  () => issue.value === null && thresholdsQuery.data.value !== undefined,
)

const canSubmit = computed(() => issue.value === null)

/** Appends a blank edge, up to the most a set has. */
function addEdge(): void {
  if (values.edges.length < MAX_EDGES) {
    values.edges = [...values.edges, '']
  }
}

/**
 * Drops one edge, down to the fewest a set has.
 *
 * @param index - Position of the edge to drop.
 */
function removeEdge(index: number): void {
  if (values.edges.length > MIN_EDGES) {
    values.edges = values.edges.filter((_, position) => position !== index)
  }
}

/**
 * Persists the zones, emitting the outcome to the parent and closing on success.
 *
 * @param current - The form values.
 */
async function submitForm(current: ZoneFormValues): Promise<void> {
  const edgesPercent = wholeEdges(current.edges.map((edge) => toNumberOrNull(edge)))
  if (edgesPercent === null || checkEdges(current.method, edgesPercent) !== null) {
    return
  }
  const edit = { method: current.method, edgesPercent }
  try {
    if (props.zoneSet) {
      await replaceMutation.mutateAsync({
        id: props.zoneSet.id,
        edit,
        version: props.zoneSet.version,
      })
      emit('success', t('training.zones.form.updateSuccess'))
    } else {
      await createMutation.mutateAsync({ kind: props.kind, sport: props.sport, ...edit })
      emit('success', t('training.zones.form.createSuccess'))
    }
    open.value = false
  } catch (error) {
    if (applyServerFieldErrors(error, setErrors, t, FORM_KEYS, { edges_percent: 'edges' })) {
      return
    }
    // The mutation refetched on settle; the set this form was opened on is out of date either way.
    const isDuplicate = isProblem(error, 'conflict')
    if (isStaleWrite(error) || isDuplicate) {
      open.value = false
    }
    emit(
      'error',
      isStaleWrite(error)
        ? t('app.staleError')
        : isDuplicate
          ? t('training.zones.form.duplicate')
          : t('training.zones.form.saveError'),
    )
  }
}

/**
 * Sets the method and starts its edges from the set being replaced, else the zones in force, when
 * they use that method; otherwise from the method's preset preferred for the sport.
 *
 * @param method - The method to start.
 */
function startMethod(method: ZoneMethod): void {
  const source = props.zoneSet ?? props.current
  values.method = method
  const edges =
    source?.method === method
      ? source.edgesPercent
      : (presetsFor(method, props.sport)[0]?.edges ?? [])
  values.edges = Array.from({ length: Math.max(edges.length, MIN_EDGES) }, (_, index) =>
    edges[index] === undefined ? '' : String(edges[index]),
  )
}

/** The method select's value; picking another method starts its edges afresh. */
const methodChoice = computed<ZoneMethod>({
  get: () => values.method,
  set: startMethod,
})

/** Seeds the form from the set being replaced, else from the zones in force, else from the first method's preset. */
function populate(): void {
  reset()
  const source = props.zoneSet ?? props.current
  startMethod(
    source && methodOptions.value.includes(source.method)
      ? source.method
      : (methodOptions.value[0] ?? 'percent_max_hr'),
  )
}

// Re-seed each time the dialog opens; the parent sets the props before opening.
watch(open, (isOpen) => {
  if (isOpen) {
    populate()
  }
})
</script>

<template>
  <FormDialog
    v-model:open="open"
    :title="isEditing ? t('training.zones.form.editTitle') : t('training.zones.form.addTitle')"
    :description="t('training.zones.form.description', { kind: kindName, sport: sportName })"
    :submit-label="isEditing ? t('training.zones.form.save') : t('training.zones.form.create')"
    :cancel-label="t('training.zones.form.cancel')"
    :close-label="t('training.zones.form.close')"
    :submitting="isSubmitting"
    :can-submit="canSubmit"
    @submit="handleSubmit"
  >
    <div class="flex flex-col gap-3">
      <FormField :label="t('training.zones.form.method')" :hint="methodHint" required>
        <template #default="{ fieldId, describedBy }">
          <Select
            :id="fieldId"
            v-model="methodChoice"
            :aria-describedby="describedBy"
            :disabled="isSubmitting"
          >
            <option v-for="method in methodOptions" :key="method" :value="method">
              {{ t(`training.zones.method.${method}`) }}
            </option>
          </Select>
        </template>
      </FormField>

      <FormField v-if="presets.length > 0" :label="t('training.zones.form.preset')">
        <template #default="{ fieldId }">
          <Select v-model="presetChoice" :id="fieldId" :disabled="isSubmitting">
            <option v-for="preset in presets" :key="preset.id" :value="preset.id">
              {{
                t('training.zones.form.presetOption', {
                  name: t(`training.zones.preset.${preset.id}`),
                  n: preset.edges.length + 1,
                })
              }}
            </option>
            <option v-if="!matchedPreset" :value="CUSTOM_PRESET">
              {{ t('training.zones.preset.custom') }}
            </option>
          </Select>
        </template>
      </FormField>

      <FormField :label="t('training.zones.form.edges')" :error="edgesError" :hint="edgesHint">
        <template #default="{ describedBy, invalid }">
          <div class="flex flex-col gap-2">
            <div v-for="(_, index) in values.edges" :key="index" class="flex items-end gap-2">
              <label class="flex flex-1 flex-col gap-1">
                <span class="text-meta font-medium text-foreground">
                  {{
                    t('training.zones.form.edgeLabel', {
                      from: zoneLabel(matchedPreset, index + 1).label,
                      to: zoneLabel(matchedPreset, index + 2).label,
                    })
                  }}
                </span>
                <input
                  v-model="values.edges[index]"
                  :class="inputFieldClass"
                  type="number"
                  :min="EDGE_BOUNDS[values.method][0]"
                  :max="EDGE_BOUNDS[values.method][1]"
                  step="1"
                  inputmode="numeric"
                  :aria-describedby="describedBy"
                  :aria-invalid="invalid"
                  :disabled="isSubmitting"
                />
              </label>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                :aria-label="t('training.zones.form.removeEdge', { n: index + 1 })"
                :disabled="isSubmitting || values.edges.length <= MIN_EDGES"
                @click="removeEdge(index)"
              >
                <Trash2 class="size-4" aria-hidden="true" />
              </Button>
            </div>
            <div class="flex flex-wrap gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                :disabled="isSubmitting || values.edges.length >= MAX_EDGES"
                @click="addEdge"
              >
                <Plus class="size-4" aria-hidden="true" />
                {{ t('training.zones.form.addEdge') }}
              </Button>
            </div>
          </div>
        </template>
      </FormField>

      <div v-if="showsPreview" class="flex flex-col gap-2 border-t border-border pt-3">
        <p class="text-caption">{{ t('training.zones.form.preview') }}</p>
        <ZoneRangeList
          v-if="previewEdges"
          :preset="matchedPreset"
          :kind="kind"
          :sport="sport"
          :edges="previewEdges"
          :units="units"
        />
        <p v-else class="text-hint">{{ t(unresolvedZonesKey(values.method, sport)) }}</p>
      </div>
    </div>
  </FormDialog>
</template>
