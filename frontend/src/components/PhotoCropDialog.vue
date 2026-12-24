<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { LoaderCircle } from '@lucide/vue'

import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Slider } from '@/components/ui/slider'
import {
  MAX_ZOOM,
  PHOTO_CROP_SIZE,
  clampCenter,
  cropRect,
  initialCenter,
  loadImage,
  maxZoom,
  panCenter,
  previewStyle,
  renderCroppedPhoto,
  type ImageSize,
  type Point,
} from '@/lib/photoCrop'

/**
 * Lets the user choose the square part of a picked photo to keep: drag (or the
 * arrow keys) moves the photo, the slider (or `+`/`-`) zooms, and for an avatar
 * a circle shows what it will show. Zoom stops where the square would fall
 * under `minSize`, and a photo smaller than that cannot be saved. Saving emits
 * a square PNG of at most `size` pixels a side; the parent uploads it and
 * closes the dialog once it is saved.
 */
const open = defineModel<boolean>('open', { required: true })

const props = withDefaults(
  defineProps<{
    /** The picked image to crop; the dialog loads it when it opens. */
    file: File | null
    /** Whether the upload is in flight; disables the buttons and shows a spinner. */
    pending?: boolean
    /** Largest side, in pixels, of the photo saved. */
    size?: number
    /** Shortest side, in image pixels, the chosen square may have. */
    minSize?: number
    /** `circle` dims what an avatar leaves out; `square` shows the whole square that is kept. */
    shape?: 'circle' | 'square'
  }>(),
  { pending: false, size: PHOTO_CROP_SIZE, minSize: 1, shape: 'circle' },
)

const emit = defineEmits<{
  /** The user saved the crop: a square PNG of at most `size` pixels a side. */
  confirm: [file: File]
}>()

const { t } = useI18n()

/** Screen pixels one arrow key press moves the photo. */
const KEY_PAN_PIXELS = 10
/** Zoom change of one `+` or `-` key press. */
const KEY_ZOOM_STEP = 0.1

const area = ref<HTMLElement | null>(null)
const loaded = ref<{ image: HTMLImageElement; url: string } | null>(null)
const zoom = ref(1)
const center = ref<Point>({ x: 0, y: 0 })
const error = ref<string | null>(null)
const dragFrom = ref<{ x: number; y: number } | null>(null)
/** Whether the chosen square is being drawn. */
const isDrawing = ref(false)
/** Counts the images shown, so a load or a drawing that ends after its image was released is dropped. */
let session = 0

const imageSize = computed<ImageSize | null>(() =>
  loaded.value
    ? { width: loaded.value.image.naturalWidth, height: loaded.value.image.naturalHeight }
    : null,
)

/** Largest zoom of the loaded image that keeps the square at least `minSize` pixels a side. */
const zoomLimit = computed(() =>
  imageSize.value ? maxZoom(imageSize.value, props.minSize) : MAX_ZOOM,
)

/** Whether the loaded image is too small to give a square of `minSize` pixels. */
const tooSmall = computed(
  () =>
    imageSize.value !== null &&
    Math.min(imageSize.value.width, imageSize.value.height) < props.minSize,
)

/** Revokes the object URL of the loaded image, if any, and drops a load or a drawing still running. */
function release(): void {
  session += 1
  isDrawing.value = false
  if (loaded.value) {
    URL.revokeObjectURL(loaded.value.url)
    loaded.value = null
  }
}

/**
 * Loads the picked file when the dialog opens with one, resetting the crop.
 *
 * @param file - The picked image.
 */
async function load(file: File): Promise<void> {
  const current = session
  error.value = null
  try {
    const result = await loadImage(file)
    // A newer pick or a close replaced this load while it decoded.
    if (session !== current) {
      URL.revokeObjectURL(result.url)
      return
    }
    loaded.value = result
    zoom.value = 1
    center.value = initialCenter({
      width: result.image.naturalWidth,
      height: result.image.naturalHeight,
    })
  } catch {
    if (session === current) {
      error.value = t('app.photoCrop.loadError')
    }
  }
}

watch(
  () => [open.value, props.file] as const,
  ([isOpen, file]) => {
    release()
    if (isOpen && file) {
      void load(file)
    }
  },
  { immediate: true },
)

onBeforeUnmount(release)

/**
 * Sets the zoom and keeps the crop inside the image.
 *
 * @param value - The new zoom, clamped to 1 – the zoom limit.
 */
function setZoom(value: number): void {
  if (!imageSize.value) {
    return
  }
  zoom.value = Math.min(Math.max(value, 1), zoomLimit.value)
  center.value = clampCenter(imageSize.value, zoom.value, center.value)
}

/**
 * Moves the crop by a drag of screen pixels.
 *
 * @param dx - Horizontal drag in screen pixels.
 * @param dy - Vertical drag in screen pixels.
 */
function pan(dx: number, dy: number): void {
  if (!imageSize.value || !area.value) {
    return
  }
  center.value = panCenter(
    imageSize.value,
    zoom.value,
    center.value,
    dx,
    dy,
    area.value.clientWidth,
  )
}

/**
 * Starts dragging the photo.
 *
 * @param event - The pointer event.
 */
function onPointerDown(event: PointerEvent): void {
  area.value?.setPointerCapture(event.pointerId)
  dragFrom.value = { x: event.clientX, y: event.clientY }
}

/**
 * Moves the photo while dragging.
 *
 * @param event - The pointer event.
 */
function onPointerMove(event: PointerEvent): void {
  if (!dragFrom.value) {
    return
  }
  pan(event.clientX - dragFrom.value.x, event.clientY - dragFrom.value.y)
  dragFrom.value = { x: event.clientX, y: event.clientY }
}

/** Ends dragging the photo. */
function onPointerUp(): void {
  dragFrom.value = null
}

/**
 * Moves and zooms the photo from the keyboard; arrows move it like a drag.
 *
 * @param event - The keyboard event.
 */
function onKeydown(event: KeyboardEvent): void {
  const moves: Record<string, [number, number]> = {
    ArrowLeft: [KEY_PAN_PIXELS, 0],
    ArrowRight: [-KEY_PAN_PIXELS, 0],
    ArrowUp: [0, KEY_PAN_PIXELS],
    ArrowDown: [0, -KEY_PAN_PIXELS],
  }
  const move = moves[event.key]
  if (move) {
    pan(...move)
  } else if (event.key === '+' || event.key === '=') {
    setZoom(zoom.value + KEY_ZOOM_STEP)
  } else if (event.key === '-') {
    setZoom(zoom.value - KEY_ZOOM_STEP)
  } else {
    return
  }
  event.preventDefault()
}

/** Draws the chosen square and emits it as the photo to upload. */
async function save(): Promise<void> {
  if (!loaded.value || !imageSize.value || tooSmall.value || isDrawing.value) {
    return
  }
  const current = session
  error.value = null
  isDrawing.value = true
  try {
    const file = await renderCroppedPhoto(
      loaded.value.image,
      cropRect(imageSize.value, zoom.value, center.value),
      props.size,
    )
    if (session === current) {
      emit('confirm', file)
    }
  } catch {
    if (session === current) {
      error.value = t('app.photoCrop.exportError')
    }
  } finally {
    if (session === current) {
      isDrawing.value = false
    }
  }
}
</script>

<template>
  <Dialog v-model:open="open">
    <DialogContent :close-label="t('app.photoCrop.close')">
      <DialogHeader>
        <DialogTitle>{{ t('app.photoCrop.title') }}</DialogTitle>
        <DialogDescription>
          {{
            shape === 'circle'
              ? t('app.photoCrop.description')
              : t('app.photoCrop.descriptionSquare')
          }}
        </DialogDescription>
      </DialogHeader>

      <div
        ref="area"
        role="group"
        tabindex="0"
        :aria-label="t('app.photoCrop.area')"
        class="relative mx-auto aspect-square w-full max-w-72 cursor-grab touch-none select-none overflow-hidden rounded-card bg-muted outline-none focus-visible:ring-3 focus-visible:ring-ring/50 active:cursor-grabbing"
        @pointerdown="onPointerDown"
        @pointermove="onPointerMove"
        @pointerup="onPointerUp"
        @pointercancel="onPointerUp"
        @keydown="onKeydown"
      >
        <!-- A local blob URL: a plain <img>, not <Image>, since the image-source seam may rewrite URLs to a CDN. -->
        <img
          v-if="loaded && imageSize"
          :src="loaded.url"
          alt=""
          draggable="false"
          class="pointer-events-none absolute max-w-none"
          :style="previewStyle(imageSize, zoom, center)"
        />
        <!-- Dims everything outside the circle an avatar shows. -->
        <svg
          v-if="shape === 'circle'"
          viewBox="0 0 100 100"
          class="pointer-events-none absolute inset-0 size-full"
          aria-hidden="true"
        >
          <path
            fill-rule="evenodd"
            class="fill-background/60"
            d="M0 0H100V100H0Z M50 0A50 50 0 1 0 50 100A50 50 0 1 0 50 0Z"
          />
        </svg>
      </div>

      <!-- An image with no room to zoom has no slider: its range would be empty. -->
      <Slider
        v-if="zoomLimit > 1"
        :model-value="[zoom]"
        :min="1"
        :max="zoomLimit"
        :step="0.01"
        :disabled="!loaded"
        :thumb-label="t('app.photoCrop.zoom')"
        class="mx-auto max-w-72"
        @update:model-value="(value) => setZoom(value?.[0] ?? 1)"
      />

      <p v-if="error" class="text-field-error" aria-live="polite">{{ error }}</p>
      <p v-else-if="tooSmall" class="text-field-error" aria-live="polite">
        {{ t('app.photoCrop.tooSmall', { size: minSize }) }}
      </p>

      <DialogFooter class="mt-1">
        <Button type="button" variant="ghost" :disabled="pending" @click="open = false">
          {{ t('app.photoCrop.cancel') }}
        </Button>
        <Button type="button" :disabled="!loaded || tooSmall || pending || isDrawing" @click="save">
          <LoaderCircle v-if="pending" class="size-4 animate-spin" aria-hidden="true" />
          <span>{{ t('app.photoCrop.save') }}</span>
        </Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
