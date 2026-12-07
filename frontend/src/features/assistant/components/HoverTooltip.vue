<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'

const props = withDefaults(
  defineProps<{
    delay?: number
    text: string
  }>(),
  {
    delay: 180,
  },
)

const anchor = ref<HTMLElement | null>(null)
const tooltip = ref<HTMLElement | null>(null)
const visible = ref(false)
const left = ref(0)
const top = ref(0)
let showTimer: number | undefined

function hide() {
  window.clearTimeout(showTimer)
  showTimer = undefined
  visible.value = false
}

async function position() {
  await nextTick()
  if (!anchor.value || !tooltip.value || !visible.value) {
    return
  }

  const anchorRect = anchor.value.getBoundingClientRect()
  const tooltipRect = tooltip.value.getBoundingClientRect()
  const margin = 10
  left.value = Math.min(
    Math.max(
      margin,
      anchorRect.left + anchorRect.width / 2 - tooltipRect.width / 2,
    ),
    window.innerWidth - tooltipRect.width - margin,
  )
  top.value =
    anchorRect.top >= tooltipRect.height + margin
      ? anchorRect.top - tooltipRect.height - 7
      : anchorRect.bottom + 7
}

function show() {
  window.clearTimeout(showTimer)
  showTimer = window.setTimeout(() => {
    visible.value = true
    void position()
  }, props.delay)
}

onMounted(() => {
  window.addEventListener('scroll', hide, true)
  window.addEventListener('resize', hide)
})

onBeforeUnmount(() => {
  window.clearTimeout(showTimer)
  window.removeEventListener('scroll', hide, true)
  window.removeEventListener('resize', hide)
})
</script>

<template>
  <span
    ref="anchor"
    class="assistant-hover-tooltip-anchor"
    @focusin="show"
    @focusout="hide"
    @mouseenter="show"
    @mouseleave="hide"
  >
    <slot></slot>
  </span>
  <Teleport to="body">
    <Transition name="assistant-hover-tooltip">
      <span
        v-if="visible"
        ref="tooltip"
        class="assistant-hover-tooltip"
        :style="{ left: `${left}px`, top: `${top}px` }"
        role="tooltip"
      >
        {{ text }}
      </span>
    </Transition>
  </Teleport>
</template>

<style scoped>
.assistant-hover-tooltip-anchor {
  display: inline-flex;
  align-items: center;
}

.assistant-hover-tooltip {
  position: fixed;
  z-index: 120;
  width: max-content;
  max-width: min(420px, calc(100vw - 20px));
  padding: 7px 10px;
  border-radius: 9px;
  background: #252525;
  box-shadow: 0 6px 20px rgb(0 0 0 / 18%);
  color: #fff;
  font-size: 12px;
  line-height: 1.5;
  pointer-events: none;
  text-align: center;
  white-space: nowrap;
}

.assistant-hover-tooltip-enter-active,
.assistant-hover-tooltip-leave-active {
  transition: opacity 100ms ease;
}

.assistant-hover-tooltip-enter-from,
.assistant-hover-tooltip-leave-to {
  opacity: 0;
}

@media (max-width: 520px) {
  .assistant-hover-tooltip {
    white-space: normal;
  }
}

@media (prefers-reduced-motion: reduce) {
  .assistant-hover-tooltip-enter-active,
  .assistant-hover-tooltip-leave-active {
    transition: none;
  }
}
</style>
