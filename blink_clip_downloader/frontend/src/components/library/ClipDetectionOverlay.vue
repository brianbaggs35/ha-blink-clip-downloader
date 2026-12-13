<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { getClipDetections } from '../../api/ai'
import type { DetectedBox } from '../../api/types'

const props = defineProps<{
  clipId: string
  currentTime: number
  /** The picture's own size in pixels, once the player knows it. The boxes are
   *  fractions of that frame, so they are drawn on a box of the same shape as
   *  the picture, not on the whole player (which the picture letterboxes
   *  inside). Unknown until the first metadata arrives: the whole area then. */
  videoWidth?: number
  videoHeight?: number
}>()

const objects = ref<DetectedBox[]>([])

/** Which broad kind a label is, for colouring. Deliberately three buckets
 *  rather than one colour per COCO class: the point of the overlay is to
 *  show at a glance where the person and the vehicle were, not to be a
 *  legend. */
function kind(label: string): string {
  if (label === 'person') return 'person'
  if (['car', 'truck', 'bus', 'motorcycle', 'bicycle'].includes(label)) return 'vehicle'
  return 'other'
}

// The modal keeps this mounted while stepping between clips, so two
// fetches can be in flight at once and the slower, earlier one would
// otherwise paint the previous clip's boxes over the current video.
let requestSeq = 0

async function load() {
  const seq = ++requestSeq
  try {
    const loaded = (await getClipDetections(props.clipId)).objects ?? []
    if (seq === requestSeq) objects.value = loaded
  } catch {
    // Silent: the overlay is an extra, and a modal that pops an error
    // because an optional decoration failed is worse than one without it.
    if (seq === requestSeq) objects.value = []
  }
}

watch(() => props.clipId, load, { immediate: true })

/** Detections are sampled seconds apart, so a box "belongs" to the window
 *  around its own timestamp rather than to a single instant — otherwise the
 *  overlay would be blank for almost the whole clip. Derived from the data
 *  rather than assumed, since the sampling interval is a setting. */
const halfWindow = computed(() => {
  const offsets = [...new Set(objects.value.map((o) => o.offset_seconds))].sort((a, b) => a - b)
  const gaps = offsets.slice(1).map((offset, i) => offset - offsets[i])
  const smallest = gaps.length ? Math.min(...gaps) : 0
  return (smallest > 0 ? smallest : 2) / 2
})

/** The picture's width over its height, or null while it is not known. */
const ratio = computed(() => {
  const w = props.videoWidth ?? 0
  const h = props.videoHeight ?? 0
  return w > 0 && h > 0 ? w / h : null
})

const visible = computed(() =>
  objects.value.filter((o) => Math.abs(o.offset_seconds - props.currentTime) <= halfWindow.value),
)
</script>

<template>
  <!-- .detection-stage is the player's own area; .detection-picture is the part of
       it the picture really covers (the player letterboxes the picture), and
       the boxes are laid out on that. -->
  <div v-if="visible.length" class="detection-stage" data-testid="detection-stage">
    <div
      class="detection-picture"
      :class="{ 'detection-picture-sized': ratio !== null }"
      :style="ratio !== null ? { '--picture-ratio': ratio } : undefined"
    >
      <svg
        class="detection-overlay"
        viewBox="0 0 100 100"
        preserveAspectRatio="none"
        aria-hidden="true"
        data-testid="detection-overlay"
      >
        <g v-for="(obj, i) in visible" :key="`${obj.label}-${obj.track_id}-${i}`">
          <rect
            :class="['detection-box', `detection-${kind(obj.label)}`]"
            :x="obj.box[0] * 100"
            :y="obj.box[1] * 100"
            :width="Math.max(0, (obj.box[2] - obj.box[0]) * 100)"
            :height="Math.max(0, (obj.box[3] - obj.box[1]) * 100)"
          />
        </g>
      </svg>
      <div class="detection-labels" aria-hidden="true">
        <span
          v-for="(obj, i) in visible"
          :key="`label-${obj.label}-${obj.track_id}-${i}`"
          :class="['detection-label', `detection-${kind(obj.label)}`]"
          :style="{ left: `${obj.box[0] * 100}%`, top: `${obj.box[1] * 100}%` }"
        >
          {{ obj.label }}
        </span>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* The stage covers the player and must never swallow a click meant for it —
   pausing by clicking the video has to keep working with the overlay on. A size
   container, so the picture's box below can be worked out from the stage's own
   width and height (no observers, and it follows resizing, theater mode and
   fullscreen by itself). */
.detection-stage {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  container-type: size;
  pointer-events: none;
  z-index: 2;
}
/* Fills the stage until the picture's shape is known; afterwards the largest box
   of that shape that fits, centred — where the player draws the picture. */
.detection-picture {
  position: relative;
  width: 100%;
  height: 100%;
}
.detection-picture-sized {
  width: min(100cqw, 100cqh * var(--picture-ratio));
  height: min(100cqh, 100cqw / var(--picture-ratio));
}
.detection-overlay,
.detection-labels {
  position: absolute;
  inset: 0;
  pointer-events: none;
}
/* An <svg> is a replaced element, so `inset: 0` alone does NOT stretch it
   the way it does the sibling label <div>: with width and height both
   auto, the used size comes from the intrinsic ratio (1:1 here, from
   `viewBox="0 0 100 100"`) and the over-constrained `bottom` is dropped.
   The overlay ended up square — as tall as the player is wide — so every
   box was drawn stretched and pushed down the frame by the video's aspect
   ratio while the labels, being a plain block box, stayed correct. */
.detection-overlay {
  width: 100%;
  height: 100%;
}
.detection-box {
  fill: none;
  /* vector-effect keeps the stroke one pixel wide despite the
     non-uniform viewBox scaling, which would otherwise stretch it into a
     wedge on any non-square video. */
  vector-effect: non-scaling-stroke;
  stroke-width: 2;
}
.detection-box.detection-person {
  stroke: #ffd166;
}
.detection-box.detection-vehicle {
  stroke: #4dd4ac;
}
.detection-box.detection-other {
  stroke: #9aa7b8;
}
.detection-label {
  position: absolute;
  transform: translateY(-100%);
  padding: 0 4px;
  font-size: 0.7rem;
  line-height: 1.35;
  border-radius: 3px 3px 0 0;
  color: #11161d;
  white-space: nowrap;
}
.detection-label.detection-person {
  background: #ffd166;
}
.detection-label.detection-vehicle {
  background: #4dd4ac;
}
.detection-label.detection-other {
  background: #9aa7b8;
}
</style>
