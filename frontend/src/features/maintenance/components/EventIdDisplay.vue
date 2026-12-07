<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'

const props = withDefaults(
  defineProps<{
    id: string
    truncate?: boolean
  }>(),
  {
    truncate: true,
  },
)

const state = ref<'idle' | 'copied' | 'error'>('idle')
let resetTimer: number | undefined

const displayId = computed(() => {
  if (!props.truncate || props.id.length <= 38) {
    return props.id
  }
  return `${props.id.slice(0, 20)}…${props.id.slice(-14)}`
})

const copyLabel = computed(() => {
  if (state.value === 'copied') {
    return '已复制事件 ID'
  }
  if (state.value === 'error') {
    return '事件 ID 复制失败'
  }
  return '复制事件 ID'
})

function resetStateLater() {
  window.clearTimeout(resetTimer)
  resetTimer = window.setTimeout(() => {
    state.value = 'idle'
  }, 1600)
}

function legacyCopyEventId(): boolean {
  const input = document.createElement('textarea')
  input.value = props.id
  input.setAttribute('readonly', '')
  Object.assign(input.style, {
    position: 'fixed',
    left: '-9999px',
    opacity: '0',
  })
  document.body.appendChild(input)
  input.select()
  const copied = document.execCommand('copy')
  input.remove()
  return copied
}

async function copyEventId() {
  try {
    let copied = false
    if (navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(props.id)
        copied = true
      } catch {
        copied = false
      }
    }
    if (!copied) {
      copied = legacyCopyEventId()
    }
    state.value = copied ? 'copied' : 'error'
  } catch {
    state.value = 'error'
  }
  resetStateLater()
}

onBeforeUnmount(() => {
  window.clearTimeout(resetTimer)
})
</script>

<template>
  <span class="event-id">
    <code :title="id" :class="{ 'event-id__code--wrapped': !truncate }">
      {{ displayId }}
    </code>
    <button
      type="button"
      class="event-id__copy"
      :class="`event-id__copy--${state}`"
      :aria-label="copyLabel"
      @click.stop="copyEventId"
    >
      <svg
        v-if="state === 'copied'"
        viewBox="0 0 20 20"
        fill="none"
        aria-hidden="true"
      >
        <path
          d="M5 10.3L8.3 13.5L15 6.5"
          stroke="currentColor"
          stroke-width="1.8"
          stroke-linecap="round"
          stroke-linejoin="round"
        />
      </svg>
      <svg v-else viewBox="0 0 20 20" fill="none" aria-hidden="true">
        <rect
          x="7"
          y="7"
          width="8.5"
          height="8.5"
          rx="1.4"
          stroke="currentColor"
          stroke-width="1.4"
        />
        <path
          d="M13 7V5.8C13 5 12.4 4.5 11.7 4.5H5.8C5 4.5 4.5 5 4.5 5.8V11.7C4.5 12.4 5 13 5.8 13H7"
          stroke="currentColor"
          stroke-width="1.4"
          stroke-linecap="round"
        />
      </svg>
    </button>
    <span class="event-id__status" aria-live="polite">{{ copyLabel }}</span>
  </span>
</template>

<style scoped>
.event-id {
  display: inline-flex;
  min-width: 0;
  max-width: 100%;
  align-items: center;
  gap: 3px;
  color: #65798b;
}

.event-id code {
  min-width: 0;
  overflow: hidden;
  color: inherit;
  font-family: "Cascadia Code", "SFMono-Regular", Consolas, monospace;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.event-id code.event-id__code--wrapped {
  overflow: visible;
  overflow-wrap: anywhere;
  text-overflow: clip;
  white-space: normal;
}

.event-id__copy {
  display: grid;
  width: 22px;
  height: 22px;
  flex: none;
  place-items: center;
  padding: 0;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: #7890a5;
}

.event-id__copy:hover,
.event-id__copy:focus-visible,
.event-id__copy--copied {
  background: #e9f2f9;
  color: #1767ad;
}

.event-id__copy--error {
  background: #fff0f2;
  color: #a94453;
}

.event-id__copy svg {
  width: 14px;
  height: 14px;
}

.event-id__status {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  clip-path: inset(50%);
  white-space: nowrap;
}
</style>
