<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { copyMessageContent } from '../clipboard'

const emit = defineEmits<{
  'tooltip-hide': []
  'tooltip-show': [
    payload: {
      immediate: boolean
      target: HTMLElement
      text: string
    },
  ]
}>()

const props = withDefaults(
  defineProps<{
    content: string
    label?: string
    richText?: boolean
  }>(),
  {
    label: '复制消息',
    richText: false,
  },
)

const state = ref<'idle' | 'copied' | 'error'>('idle')
let resetTimer: number | undefined

const buttonLabel = computed(() => {
  if (state.value === 'copied') {
    return '已复制'
  }
  if (state.value === 'error') {
    return '复制失败'
  }
  return '复制'
})

const accessibleLabel = computed(() => {
  if (state.value === 'copied') {
    return '消息已复制'
  }
  if (state.value === 'error') {
    return '消息复制失败'
  }
  return props.label
})

function resetStateLater() {
  window.clearTimeout(resetTimer)
  resetTimer = window.setTimeout(() => {
    state.value = 'idle'
  }, 1600)
}

async function copy() {
  const copied = await copyMessageContent(props.content, props.richText)
  state.value = copied ? 'copied' : 'error'
  resetStateLater()
}

function showTooltip(event: MouseEvent | FocusEvent, immediate: boolean) {
  const target = event.currentTarget
  if (target instanceof HTMLElement) {
    emit('tooltip-show', {
      immediate,
      target,
      text: '复制',
    })
  }
}

onBeforeUnmount(() => {
  window.clearTimeout(resetTimer)
})
</script>

<template>
  <button
    type="button"
    class="assistant-copy-button"
    :class="`assistant-copy-button--${state}`"
    :aria-label="accessibleLabel"
    @blur="emit('tooltip-hide')"
    @click.stop="copy"
    @focus="showTooltip($event, true)"
    @mouseenter="showTooltip($event, false)"
    @mouseleave="emit('tooltip-hide')"
  >
    <svg
      v-if="state === 'copied'"
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
    >
      <path
        d="M6 12.5L10 16.3L18 7.8"
        stroke="currentColor"
        stroke-width="1.9"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
    </svg>
    <svg
      v-else-if="state === 'error'"
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
    >
      <circle
        cx="12"
        cy="12"
        r="7.8"
        stroke="currentColor"
        stroke-width="1.5"
      />
      <path
        d="M12 8V12.5M12 16V16.1"
        stroke="currentColor"
        stroke-width="1.7"
        stroke-linecap="round"
      />
    </svg>
    <svg v-else viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect
        x="8"
        y="8"
        width="10.5"
        height="10.5"
        rx="1.8"
        stroke="currentColor"
        stroke-width="1.5"
      />
      <path
        d="M15.5 8V6.8C15.5 5.8 14.7 5 13.7 5H6.8C5.8 5 5 5.8 5 6.8V13.7C5 14.7 5.8 15.5 6.8 15.5H8"
        stroke="currentColor"
        stroke-width="1.5"
        stroke-linecap="round"
      />
    </svg>
    <span class="assistant-copy-button__status" aria-live="polite">
      {{ buttonLabel }}
    </span>
  </button>
</template>

<style scoped>
.assistant-copy-button {
  position: relative;
  display: grid;
  width: 26px;
  height: 26px;
  place-items: center;
  padding: 0;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: #7890a5;
  line-height: 1;
  transition:
    background 120ms ease,
    color 120ms ease;
}

.assistant-copy-button:hover,
.assistant-copy-button:focus-visible,
.assistant-copy-button--copied,
.assistant-copy-button--error {
  background: #edf3f8;
  color: #3b709b;
}

.assistant-copy-button--error {
  color: #9a5656;
}

.assistant-copy-button svg {
  width: 16px;
  height: 16px;
}

.assistant-copy-button__status {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  clip-path: inset(50%);
  white-space: nowrap;
}

@media (prefers-reduced-motion: reduce) {
  .assistant-copy-button {
    transition: none;
  }
}
</style>
