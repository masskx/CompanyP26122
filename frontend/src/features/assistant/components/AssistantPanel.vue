<script setup lang="ts">
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from 'vue'
import MessageCopyButton from './MessageCopyButton.vue'
import {
  assistantWorkDuration,
  formatWorkDuration,
} from '../duration'
import { renderMarkdown } from '../markdown'
import { ASSISTANT_PROMPTS } from '../prompts'
import {
  activeQuestionAt,
  distanceFromBottom,
  FOLLOW_LATEST_THRESHOLD,
  isNearBottom,
  SCROLL_TO_LATEST_BUTTON_THRESHOLD,
} from '../scroll'
import { useAssistantStore } from '../stores/assistant'
import type {
  AssistantCitation,
  AssistantMessage,
  AssistantSession,
} from '../types'

const assistant = useAssistantStore()
const composer = ref<HTMLTextAreaElement | null>(null)
const mainPanel = ref<HTMLElement | null>(null)
const messageList = ref<HTMLElement | null>(null)
const questionRail = ref<HTMLElement | null>(null)
const panel = ref<HTMLElement | null>(null)
const historyPanel = ref<HTMLElement | null>(null)
const deleteDialog = ref<HTMLElement | null>(null)
const sidebarCollapsed = ref(false)
const editingSessionId = ref<string | null>(null)
const renameDraft = ref('')
const renameSaving = ref(false)
const deleteCandidate = ref<AssistantSession | null>(null)
const deleteSaving = ref(false)
const followsLatest = ref(true)
const distanceFromLatest = ref(0)
const activeUserQuestionId = ref<string | null>(null)
const sessionTooltip = ref<{
  left: number
  placement: 'above' | 'below'
  title: string
  top: number
} | null>(null)
const COMPOSER_MAX_HEIGHT = 132
const TOOLTIP_DELAY = 300
const messageTimeFormatter = new Intl.DateTimeFormat('zh-CN', {
  hour: '2-digit',
  hour12: false,
  minute: '2-digit',
  timeZone: 'Asia/Taipei',
})
const fullMessageTimeFormatter = new Intl.DateTimeFormat('zh-CN', {
  day: 'numeric',
  hour: '2-digit',
  hour12: false,
  minute: '2-digit',
  month: 'long',
  second: '2-digit',
  timeZone: 'Asia/Taipei',
  timeZoneName: 'shortOffset',
  weekday: 'long',
  year: 'numeric',
})
let previousBodyOverflow = ''
let scrollFrame: number | undefined
let tooltipTimer: number | undefined

const sidebarToggleLabel = computed(() =>
  sidebarCollapsed.value ? '展开会话侧栏' : '收起会话侧栏',
)
const userQuestions = computed(() =>
  assistant.messages
    .filter((message) => message.role === 'user' && message.content.trim())
    .map((message) => ({
      content: message.content,
      id: message.id,
    })),
)

const focusableSelector = [
  'button:not([disabled])',
  'textarea:not([disabled])',
  'input:not([disabled])',
  'select:not([disabled])',
  'a[href]',
  '[tabindex]:not([tabindex="-1"])',
].join(',')

function formatCitationMeta(citation: AssistantCitation): string {
  return [citation.source, citation.section, citation.version]
    .filter((value) => value.trim().length > 0)
    .join(' · ')
}

function formatMessageTime(value: string): string {
  const timestamp = new Date(value)
  return Number.isNaN(timestamp.getTime())
    ? ''
    : messageTimeFormatter.format(timestamp)
}

function formatFullMessageTime(value: string): string {
  const timestamp = new Date(value)
  return Number.isNaN(timestamp.getTime())
    ? ''
    : fullMessageTimeFormatter.format(timestamp)
}

function canCopyAssistantMessage(message: AssistantMessage): boolean {
  return (
    message.status !== 'processing' &&
    message.content.trim().length > 0
  )
}

function assistantWorkDurationLabel(message: AssistantMessage): string | null {
  return formatWorkDuration(
    assistantWorkDuration(assistant.messages, message),
  )
}

function updateScrollState() {
  const list = messageList.value
  if (!list) {
    return
  }
  const metrics = {
    clientHeight: list.clientHeight,
    scrollHeight: list.scrollHeight,
    scrollTop: list.scrollTop,
  }
  distanceFromLatest.value = distanceFromBottom(metrics)
  followsLatest.value = isNearBottom(metrics, FOLLOW_LATEST_THRESHOLD)
}

function updateContentColumnMetrics() {
  const list = messageList.value
  const main = mainPanel.value
  if (!list || !main) {
    return
  }
  const scrollbarWidth = Math.max(0, list.offsetWidth - list.clientWidth)
  main.style.setProperty(
    '--assistant-scrollbar-width',
    `${scrollbarWidth}px`,
  )
}

function findUserMessageElement(messageId: string): HTMLElement | null {
  return (
    Array.from(
      messageList.value?.querySelectorAll<HTMLElement>(
        '.assistant-user-message',
      ) ?? [],
    ).find((element) => element.dataset.messageId === messageId) ?? null
  )
}

function ensureActiveQuestionVisible(messageId: string) {
  const rail = questionRail.value
  if (!rail) {
    return
  }
  const button = Array.from(
    rail.querySelectorAll<HTMLElement>('[data-question-id]'),
  ).find((element) => element.dataset.questionId === messageId)
  if (!button) {
    return
  }

  const top = button.offsetTop
  const bottom = top + button.offsetHeight
  if (top < rail.scrollTop + 4) {
    rail.scrollTop = Math.max(0, top - 4)
  } else if (bottom > rail.scrollTop + rail.clientHeight - 4) {
    rail.scrollTop = bottom - rail.clientHeight + 4
  }
}

function updateActiveUserQuestion() {
  const list = messageList.value
  const questions = userQuestions.value
  if (!list || questions.length === 0) {
    activeUserQuestionId.value = null
    return
  }

  const listRect = list.getBoundingClientRect()
  const anchor = listRect.top + Math.min(180, list.clientHeight * 0.28)
  const elements = new Map(
    Array.from(
      list.querySelectorAll<HTMLElement>('.assistant-user-message'),
    ).map((element) => [element.dataset.messageId, element]),
  )
  const positions = questions.flatMap((question) => {
    const element = elements.get(question.id)
    return element
      ? [{ id: question.id, top: element.getBoundingClientRect().top }]
      : []
  })
  const activeId = activeQuestionAt(positions, anchor)
  activeUserQuestionId.value = activeId
  if (activeId) {
    void nextTick(() => ensureActiveQuestionVisible(activeId))
  }
}

function jumpToUserQuestion(messageId: string) {
  const list = messageList.value
  const element = findUserMessageElement(messageId)
  if (!list || !element) {
    return
  }

  hideSessionTooltip()
  followsLatest.value = false
  activeUserQuestionId.value = messageId
  const listRect = list.getBoundingClientRect()
  const elementRect = element.getBoundingClientRect()
  list.scrollTo({
    top: Math.max(0, list.scrollTop + elementRect.top - listRect.top - 24),
    behavior: 'smooth',
  })
}

function scheduleScrollToLatest(force = false) {
  if (force) {
    followsLatest.value = true
    distanceFromLatest.value = 0
  }
  if (!followsLatest.value) {
    return
  }

  void nextTick(() => {
    if (!followsLatest.value) {
      return
    }
    window.cancelAnimationFrame(scrollFrame ?? 0)
    scrollFrame = window.requestAnimationFrame(() => {
      scrollFrame = undefined
      if (!followsLatest.value || !messageList.value) {
        return
      }
      messageList.value.scrollTop = messageList.value.scrollHeight
      updateScrollState()
      updateActiveUserQuestion()
    })
  })
}

function jumpToLatest() {
  hideSessionTooltip()
  scheduleScrollToLatest(true)
}

function handleMessageScroll() {
  hideSessionTooltip()
  updateScrollState()
  updateActiveUserQuestion()
}

function handleMessageWheel(event: WheelEvent) {
  if (event.deltaY < 0) {
    followsLatest.value = false
  }
}

function resizeComposer() {
  const element = composer.value
  if (!element) {
    return
  }
  element.style.height = 'auto'
  const nextHeight = Math.min(
    Math.max(element.scrollHeight, 48),
    COMPOSER_MAX_HEIGHT,
  )
  element.style.height = `${nextHeight}px`
  element.style.overflowY =
    element.scrollHeight > COMPOSER_MAX_HEIGHT ? 'auto' : 'hidden'
}

function handleWindowResize() {
  hideSessionTooltip()
  resizeComposer()
  updateContentColumnMetrics()
  updateScrollState()
  updateActiveUserQuestion()
}

function hideSessionTooltip() {
  window.clearTimeout(tooltipTimer)
  tooltipTimer = undefined
  sessionTooltip.value = null
}

function prepareSessionTitleScroll(event: Event) {
  const target = event.currentTarget
  if (!(target instanceof HTMLElement)) {
    return
  }
  const viewport = target.querySelector<HTMLElement>(
    '.assistant-history__title',
  )
  const label = target.querySelector<HTMLElement>(
    '.assistant-history__title-text',
  )
  if (!viewport || !label) {
    return
  }

  viewport.style.removeProperty('--assistant-title-shift')
  viewport.style.removeProperty('--assistant-title-duration')
  const overflow = label.scrollWidth - viewport.clientWidth
  if (overflow <= 4) {
    return
  }

  const distance = overflow + 8
  viewport.style.setProperty('--assistant-title-shift', `-${distance}px`)
  viewport.style.setProperty(
    '--assistant-title-duration',
    `${Math.min(5, Math.max(1.2, distance / 55))}s`,
  )
}

function showFloatingTooltip(payload: {
  immediate: boolean
  target: HTMLElement
  text: string
}) {
  hideSessionTooltip()
  const text = payload.text.trim()
  const target = payload.target
  if (!text || !target.isConnected) {
    return
  }

  const place = () => {
    if (!target.isConnected) {
      return
    }
    const rect = target.getBoundingClientRect()
    const maxWidth = Math.min(520, window.innerWidth - 24)
    const left = Math.min(
      Math.max(12, rect.left),
      Math.max(12, window.innerWidth - maxWidth - 12),
    )
    const placement = rect.top >= 72 ? 'above' : 'below'
    sessionTooltip.value = {
      left,
      placement,
      title: text,
      top: placement === 'above' ? rect.top - 8 : rect.bottom + 8,
    }
  }

  if (payload.immediate) {
    place()
    return
  }
  tooltipTimer = window.setTimeout(place, TOOLTIP_DELAY)
}

function showFloatingTooltipForEvent(
  event: Event,
  text: string,
  immediate = false,
) {
  const target = event.currentTarget
  if (target instanceof HTMLElement) {
    showFloatingTooltip({ immediate, target, text })
  }
}

async function submitMessage() {
  if (!assistant.sendMessage()) {
    return
  }

  jumpToLatest()
  await nextTick()
  resizeComposer()
  composer.value?.focus()
}

function usePrompt(prompt: string) {
  assistant.draft = prompt
  void submitMessage()
}

async function startNewConversation() {
  assistant.startNewConversation()
  await nextTick()
  jumpToLatest()
  resizeComposer()
  composer.value?.focus()
}

async function selectSession(sessionId: string) {
  hideSessionTooltip()
  await assistant.selectSession(sessionId)
  await nextTick()
  jumpToLatest()
  resizeComposer()
  composer.value?.focus()
}

async function loadOlderMessages() {
  const list = messageList.value
  if (!list) {
    await assistant.loadMoreMessages()
    return
  }

  followsLatest.value = false
  const distanceFromBottomBefore = list.scrollHeight - list.scrollTop
  await assistant.loadMoreMessages()
  await nextTick()
  list.scrollTop = Math.max(0, list.scrollHeight - distanceFromBottomBefore)
  updateContentColumnMetrics()
  updateScrollState()
  updateActiveUserQuestion()
}

async function beginRename(session: AssistantSession) {
  hideSessionTooltip()
  editingSessionId.value = session.id
  renameDraft.value = session.title
  await nextTick()
  const input =
    historyPanel.value?.querySelector<HTMLInputElement>(
      '.assistant-history__rename input',
    )
  input?.focus()
  input?.select()
}

function cancelRename() {
  editingSessionId.value = null
  renameDraft.value = ''
  renameSaving.value = false
}

async function saveRename() {
  const sessionId = editingSessionId.value
  if (!sessionId || renameSaving.value) {
    return
  }
  renameSaving.value = true
  const saved = await assistant.renameSession(sessionId, renameDraft.value)
  renameSaving.value = false
  if (saved || !assistant.sessions.some((session) => session.id === sessionId)) {
    cancelRename()
  }
}

async function requestDelete(session: AssistantSession) {
  hideSessionTooltip()
  deleteCandidate.value = session
  await nextTick()
  deleteDialog.value?.querySelector<HTMLElement>('button')?.focus()
}

async function confirmDelete() {
  const session = deleteCandidate.value
  if (!session || deleteSaving.value) {
    return
  }
  deleteSaving.value = true
  const deleted = await assistant.deleteSession(session.id)
  deleteSaving.value = false
  if (deleted) {
    deleteCandidate.value = null
    await nextTick()
    jumpToLatest()
    resizeComposer()
    composer.value?.focus()
  }
}

async function toggleAssistantSidebar() {
  hideSessionTooltip()
  sidebarCollapsed.value = !sidebarCollapsed.value
  await nextTick()
  updateContentColumnMetrics()
  updateScrollState()
  updateActiveUserQuestion()
}

function handleComposerKeydown(event: KeyboardEvent) {
  if (
    event.key === 'Enter' &&
    !event.shiftKey &&
    !event.isComposing
  ) {
    event.preventDefault()
    void submitMessage()
  }
}

function getFocusableElements(): HTMLElement[] {
  const root = deleteCandidate.value ? deleteDialog.value : panel.value
  if (!root) {
    return []
  }

  return Array.from(
    root.querySelectorAll<HTMLElement>(focusableSelector),
  ).filter((element) => element.offsetParent !== null)
}

function handleWindowKeydown(event: KeyboardEvent) {
  if (!assistant.isOpen) {
    return
  }

  if (event.key === 'Escape') {
    event.preventDefault()

    if (sessionTooltip.value) {
      hideSessionTooltip()
      return
    }

    if (deleteCandidate.value) {
      deleteCandidate.value = null
      return
    }

    if (editingSessionId.value) {
      cancelRename()
      return
    }

    assistant.close()
    return
  }

  if (event.key !== 'Tab') {
    return
  }

  const focusable = getFocusableElements()
  if (focusable.length === 0) {
    event.preventDefault()
    return
  }

  const first = focusable[0]
  const last = focusable[focusable.length - 1]
  const active = document.activeElement

  if (event.shiftKey && (active === first || !panel.value?.contains(active))) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && active === last) {
    event.preventDefault()
    first.focus()
  }
}

watch(
  () => assistant.currentSession?.id,
  () => {
    jumpToLatest()
    void nextTick(updateActiveUserQuestion)
  },
)

watch(
  () => assistant.messages,
  () => {
    scheduleScrollToLatest()
    void nextTick(() => {
      updateContentColumnMetrics()
      updateActiveUserQuestion()
    })
  },
  { deep: true },
)

watch(
  () => userQuestions.value.map((question) => question.id).join('|'),
  () => {
    void nextTick(updateActiveUserQuestion)
  },
)

watch(
  () => assistant.draft,
  () => {
    void nextTick(resizeComposer)
  },
)

watch(
  () => assistant.isOpen,
  (isOpen) => {
    if (!isOpen) {
      hideSessionTooltip()
    }
  },
)

onMounted(() => {
  previousBodyOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  window.addEventListener('keydown', handleWindowKeydown)
  window.addEventListener('resize', handleWindowResize)
  void nextTick(() => {
    composer.value?.focus()
    resizeComposer()
    updateContentColumnMetrics()
    updateScrollState()
    updateActiveUserQuestion()
  })
})

onBeforeUnmount(() => {
  document.body.style.overflow = previousBodyOverflow
  window.removeEventListener('keydown', handleWindowKeydown)
  window.removeEventListener('resize', handleWindowResize)
  window.clearTimeout(tooltipTimer)
  window.cancelAnimationFrame(scrollFrame ?? 0)
})
</script>

<template>
  <Teleport to="body">
    <Transition name="assistant-modal">
      <div
        v-if="assistant.isOpen"
        class="assistant-mask"
        @mousedown.self="assistant.close"
      >
        <section
          ref="panel"
          class="assistant-window"
          :class="{ 'assistant-window--sidebar-collapsed': sidebarCollapsed }"
          role="dialog"
          aria-modal="true"
          aria-labelledby="assistant-panel-title"
        >
          <aside
            id="assistant-history"
            ref="historyPanel"
            class="assistant-sidebar"
            aria-label="智能助手会话历史"
          >
            <div class="assistant-brand">
              <span class="assistant-brand__icon" aria-hidden="true">
                <svg viewBox="0 0 24 24" fill="none">
                  <rect
                    x="3.5"
                    y="6"
                    width="17"
                    height="13"
                    rx="4"
                    stroke="currentColor"
                    stroke-width="1.7"
                  />
                  <path
                    d="M12 2.8V6M8.2 11H8.1M15.8 11H15.7M8 15H16"
                    stroke="currentColor"
                    stroke-width="1.7"
                    stroke-linecap="round"
                  />
                </svg>
              </span>
              <b>MES 智能助手</b>
              <button
                type="button"
                class="assistant-history-toggle assistant-sidebar-toggle"
                :aria-label="sidebarToggleLabel"
                aria-controls="assistant-history"
                @click="toggleAssistantSidebar"
                @mouseenter="
                  showFloatingTooltipForEvent($event, sidebarToggleLabel)
                "
                @mouseleave="hideSessionTooltip"
              >
                <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
                  <rect
                    x="4"
                    y="4"
                    width="16"
                    height="16"
                    rx="4"
                    stroke="currentColor"
                    stroke-width="1.7"
                  />
                  <path
                    d="M9 4V20"
                    stroke="currentColor"
                    stroke-width="1.7"
                  />
                </svg>
              </button>
            </div>

            <button
              type="button"
              class="assistant-new-chat"
              @click="startNewConversation"
            >
              <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
                <path
                  d="M12 5V19M5 12H19"
                  stroke="currentColor"
                  stroke-width="1.8"
                  stroke-linecap="round"
                />
              </svg>
              新建对话
            </button>

            <small class="assistant-history-label">最近对话</small>

            <div class="assistant-history" @scroll.passive="hideSessionTooltip">
              <p v-if="assistant.isLoadingSessions && assistant.sessions.length === 0">
                正在加载对话…
              </p>
              <p
                v-else-if="
                  assistant.sessionError && assistant.sessions.length === 0
                "
                class="assistant-history__error"
              >
                {{ assistant.sessionError }}
                <button type="button" @click="assistant.loadSessions(true)">
                  重试
                </button>
              </p>
              <p v-else-if="assistant.sessions.length === 0">
                暂无历史对话
              </p>
              <div
                v-for="session in assistant.sessions"
                v-else
                :key="session.id"
                class="assistant-history__row"
                @focusin="prepareSessionTitleScroll"
                @mouseenter="prepareSessionTitleScroll"
              >
                <form
                  v-if="editingSessionId === session.id"
                  class="assistant-history__rename"
                  @submit.prevent="saveRename"
                  @keydown.esc.prevent="cancelRename"
                >
                  <input
                    v-model="renameDraft"
                    type="text"
                    maxlength="200"
                    aria-label="会话名称"
                    :disabled="renameSaving"
                  />
                  <button type="submit" :disabled="renameSaving">
                    {{ renameSaving ? '保存中' : '保存' }}
                  </button>
                  <button type="button" :disabled="renameSaving" @click="cancelRename">
                    取消
                  </button>
                </form>
                <template v-else>
                  <button
                    type="button"
                    class="assistant-history__item"
                    :class="{
                      'assistant-history__item--active':
                        session.id === assistant.activeSessionId,
                    }"
                    :aria-current="
                      session.id === assistant.activeSessionId
                        ? 'true'
                        : undefined
                    "
                    :aria-label="`打开会话：${session.title}`"
                    @click="selectSession(session.id)"
                  >
                    <span class="assistant-history__title">
                      <b class="assistant-history__title-text">
                        {{ session.title }}
                      </b>
                    </span>
                  </button>
                  <div class="assistant-history__actions">
                    <button
                      v-if="!session.isDraft"
                      type="button"
                      aria-label="重命名会话"
                      @blur="hideSessionTooltip"
                      @click="beginRename(session)"
                      @focus="
                        showFloatingTooltipForEvent($event, '重命名', true)
                      "
                      @mouseenter="
                        showFloatingTooltipForEvent($event, '重命名')
                      "
                      @mouseleave="hideSessionTooltip"
                    >
                      <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
                        <path
                          d="M5 16.8V19H7.2L16.8 9.4L14.6 7.2L5 16.8Z"
                          stroke="currentColor"
                          stroke-width="1.5"
                          stroke-linejoin="round"
                        />
                        <path
                          d="M13.4 8.4L15.6 10.6"
                          stroke="currentColor"
                          stroke-width="1.5"
                        />
                      </svg>
                    </button>
                    <button
                      type="button"
                      aria-label="删除会话"
                      @blur="hideSessionTooltip"
                      @click="requestDelete(session)"
                      @focus="
                        showFloatingTooltipForEvent($event, '删除', true)
                      "
                      @mouseenter="showFloatingTooltipForEvent($event, '删除')"
                      @mouseleave="hideSessionTooltip"
                    >
                      <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
                        <path
                          d="M7 8H17M9 8V6H15V8M9 11V17M12 11V17M15 11V17M8 8L9 19H15L16 8"
                          stroke="currentColor"
                          stroke-width="1.5"
                          stroke-linecap="round"
                          stroke-linejoin="round"
                        />
                      </svg>
                    </button>
                  </div>
                </template>
              </div>
              <button
                v-if="assistant.sessionHasMore"
                type="button"
                class="assistant-history__more"
                :disabled="assistant.isLoadingMoreSessions"
                @click="assistant.loadMoreSessions()"
              >
                {{
                  assistant.isLoadingMoreSessions ? '加载中…' : '加载更多对话'
                }}
              </button>
            </div>

            <div class="assistant-knowledge">
              <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
                <path
                  d="M4.5 6.2L12 3.8L19.5 6.2V17.8L12 20.2L4.5 17.8V6.2Z"
                  stroke="currentColor"
                  stroke-width="1.5"
                  stroke-linejoin="round"
                />
                <path
                  d="M4.8 6.4L12 9L19.2 6.4M12 9V20"
                  stroke="currentColor"
                  stroke-width="1.5"
                  stroke-linejoin="round"
                />
              </svg>
              <div>MES 系统知识库</div>
            </div>
          </aside>

          <div
            v-if="deleteCandidate"
            class="assistant-confirm-scrim"
            @mousedown.self="deleteCandidate = null"
          >
            <section
              ref="deleteDialog"
              class="assistant-confirm"
              role="alertdialog"
              aria-modal="true"
              aria-labelledby="assistant-delete-title"
            >
              <h3 id="assistant-delete-title">删除这条对话？</h3>
              <p>“{{ deleteCandidate.title }}”及其历史消息将从会话列表中移除。</p>
              <div>
                <button
                  type="button"
                  :disabled="deleteSaving"
                  @click="deleteCandidate = null"
                >
                  取消
                </button>
                <button
                  type="button"
                  class="danger"
                  :disabled="deleteSaving"
                  @click="confirmDelete"
                >
                  {{ deleteSaving ? '删除中…' : '删除' }}
                </button>
              </div>
            </section>
          </div>

          <div ref="mainPanel" class="assistant-main">
            <header class="assistant-main__header">
              <div class="assistant-main__title">
                <button
                  v-if="sidebarCollapsed"
                  type="button"
                  class="assistant-history-toggle"
                  :aria-label="sidebarToggleLabel"
                  aria-controls="assistant-history"
                  @click="toggleAssistantSidebar"
                  @mouseenter="
                    showFloatingTooltipForEvent($event, sidebarToggleLabel)
                  "
                  @mouseleave="hideSessionTooltip"
                >
                  <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
                    <rect
                      x="4"
                      y="4"
                      width="16"
                      height="16"
                      rx="4"
                      stroke="currentColor"
                      stroke-width="1.7"
                    />
                    <path
                      d="M9 4V20"
                      stroke="currentColor"
                      stroke-width="1.7"
                    />
                  </svg>
                </button>
                <div>
                  <h2
                    id="assistant-panel-title"
                    :tabindex="assistant.currentSession?.title ? 0 : undefined"
                    :aria-label="
                      assistant.currentSession?.title || 'MES 智能助手'
                    "
                    @mouseenter="
                      showFloatingTooltipForEvent(
                        $event,
                        assistant.currentSession?.title || '',
                      )
                    "
                    @mouseleave="hideSessionTooltip"
                    @focus="
                      showFloatingTooltipForEvent(
                        $event,
                        assistant.currentSession?.title || '',
                        true,
                      )
                    "
                    @blur="hideSessionTooltip"
                  >
                    {{ assistant.currentSession?.title || 'MES 智能助手' }}
                  </h2>
                </div>
              </div>

              <button
                type="button"
                class="assistant-close"
                aria-label="关闭智能助手"
                @click="assistant.close"
              >
                <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
                  <path
                    d="M6.5 6.5L17.5 17.5M17.5 6.5L6.5 17.5"
                    stroke="currentColor"
                    stroke-width="1.7"
                    stroke-linecap="round"
                  />
                </svg>
              </button>
            </header>

            <div class="assistant-content-shell">
            <div
              ref="messageList"
              class="assistant-content"
              @scroll.passive="handleMessageScroll"
              @wheel.passive="handleMessageWheel"
            >
              <div
                v-if="assistant.sessionError"
                class="assistant-session-notice"
                role="status"
              >
                <span>{{ assistant.sessionError }}</span>
                <button type="button" @click="assistant.clearSessionError()">
                  关闭
                </button>
              </div>
              <div
                v-if="assistant.currentSession && assistant.isLoadingMessages"
                class="assistant-message-loading"
              >
                正在加载历史消息…
              </div>
              <div
                v-if="
                  assistant.messages.length === 0 &&
                  !assistant.isLoadingMessages
                "
                class="assistant-welcome"
              >
                <span class="assistant-welcome__icon" aria-hidden="true">
                  <svg viewBox="0 0 24 24" fill="none">
                    <rect
                      x="3.5"
                      y="6"
                      width="17"
                      height="13"
                      rx="4"
                      stroke="currentColor"
                      stroke-width="1.6"
                    />
                    <path
                      d="M12 2.8V6M8.2 11H8.1M15.8 11H15.7M8 15H16"
                      stroke="currentColor"
                      stroke-width="1.6"
                      stroke-linecap="round"
                    />
                  </svg>
                </span>
                <h3>有什么可以帮你？</h3>
                <p>查询维护知识，解读设备事件，获取可核查的维护建议。</p>

                <div class="assistant-prompts">
                  <button
                    v-for="prompt in ASSISTANT_PROMPTS"
                    :key="prompt.id"
                    type="button"
                    class="assistant-prompt"
                    @click="usePrompt(prompt.prompt)"
                  >
                    <span class="assistant-prompt__icon" aria-hidden="true">
                      <svg
                        v-if="prompt.icon === 'maintenance'"
                        viewBox="0 0 24 24"
                        fill="none"
                      >
                        <path
                          d="M12 20.3C8.1 17.7 4.8 14.6 4.8 10.5C4.8 7.9 6.7 6.2 9 6.2C10.4 6.2 11.5 6.8 12 7.8C12.5 6.8 13.6 6.2 15 6.2C17.3 6.2 19.2 7.9 19.2 10.5C19.2 14.6 15.9 17.7 12 20.3Z"
                          stroke="currentColor"
                          stroke-width="1.5"
                          stroke-linejoin="round"
                        />
                        <path
                          d="M8 12H10L11.2 9.8L13 14L14.2 12H16"
                          stroke="currentColor"
                          stroke-width="1.4"
                          stroke-linecap="round"
                          stroke-linejoin="round"
                        />
                      </svg>
                      <svg
                        v-else-if="prompt.icon === 'event'"
                        viewBox="0 0 24 24"
                        fill="none"
                      >
                        <path
                          d="M5 19V5H19V19H5Z"
                          stroke="currentColor"
                          stroke-width="1.5"
                          stroke-linejoin="round"
                        />
                        <path
                          d="M8 15L11 11.6L13.2 13.4L16.5 9"
                          stroke="currentColor"
                          stroke-width="1.5"
                          stroke-linecap="round"
                          stroke-linejoin="round"
                        />
                      </svg>
                      <svg
                        v-else-if="prompt.icon === 'detector'"
                        viewBox="0 0 24 24"
                        fill="none"
                      >
                        <circle
                          cx="12"
                          cy="12"
                          r="2.2"
                          stroke="currentColor"
                          stroke-width="1.5"
                        />
                        <path
                          d="M7.8 7.8C5.5 10.1 5.5 13.9 7.8 16.2M16.2 7.8C18.5 10.1 18.5 13.9 16.2 16.2M4.8 4.8C1.2 8.4 1.2 15.6 4.8 19.2M19.2 4.8C22.8 8.4 22.8 15.6 19.2 19.2"
                          stroke="currentColor"
                          stroke-width="1.5"
                          stroke-linecap="round"
                        />
                      </svg>
                      <svg
                        v-else
                        viewBox="0 0 24 24"
                        fill="none"
                      >
                        <path
                          d="M4.5 6.2L12 3.8L19.5 6.2V17.8L12 20.2L4.5 17.8V6.2Z"
                          stroke="currentColor"
                          stroke-width="1.5"
                          stroke-linejoin="round"
                        />
                        <path
                          d="M4.8 6.4L12 9L19.2 6.4M12 9V20"
                          stroke="currentColor"
                          stroke-width="1.5"
                          stroke-linejoin="round"
                        />
                      </svg>
                    </span>
                    <span class="assistant-prompt__copy">
                      <b>{{ prompt.title }}</b>
                      <span>{{ prompt.description }}</span>
                    </span>
                    <svg
                      class="assistant-prompt__arrow"
                      viewBox="0 0 24 24"
                      fill="none"
                      aria-hidden="true"
                    >
                      <path
                        d="M8 16L16 8M10 8H16V14"
                        stroke="currentColor"
                        stroke-width="1.4"
                        stroke-linecap="round"
                        stroke-linejoin="round"
                      />
                    </svg>
                  </button>
                </div>
              </div>

              <div v-else class="assistant-conversation">
                <button
                  v-if="assistant.currentSession?.hasMoreMessages"
                  type="button"
                  class="assistant-load-older"
                  :disabled="assistant.isLoadingMoreMessages"
                  @click="loadOlderMessages"
                >
                  {{
                    assistant.isLoadingMoreMessages
                      ? '正在加载更早消息…'
                      : '加载更早消息'
                  }}
                </button>
                <template
                  v-for="message in assistant.messages"
                  :key="message.id"
                >
                  <article
                    v-if="message.role === 'user'"
                    class="assistant-user-message"
                    :data-message-id="message.id"
                    :data-request-id="message.requestId"
                  >
                    <div class="assistant-user-message__body">
                      <p>{{ message.content }}</p>
                      <div class="assistant-user-message__actions">
                        <time
                          :aria-label="formatFullMessageTime(message.createdAt)"
                          :datetime="message.createdAt"
                          @mouseenter="
                            showFloatingTooltipForEvent(
                              $event,
                              formatFullMessageTime(message.createdAt),
                            )
                          "
                          @mouseleave="hideSessionTooltip"
                        >
                          {{ formatMessageTime(message.createdAt) }}
                        </time>
                        <MessageCopyButton
                          v-if="message.content.trim()"
                          :content="message.content"
                          label="复制用户消息"
                          @tooltip-hide="hideSessionTooltip"
                          @tooltip-show="showFloatingTooltip"
                        />
                      </div>
                    </div>
                  </article>

                  <article
                    v-else-if="message.status === 'processing'"
                    class="assistant-progress"
                    :data-message-id="message.id"
                    :data-request-id="message.requestId"
                  >
                    <header>
                      <span class="assistant-progress__title">
                        <span class="assistant-spinner" aria-hidden="true">
                          <svg viewBox="0 0 24 24" fill="none">
                            <path
                              d="M20 12A8 8 0 1 1 16.2 5"
                              stroke="currentColor"
                              stroke-width="2"
                              stroke-linecap="round"
                            />
                          </svg>
                        </span>
                        <span>
                          <b>正在分析</b>
                        </span>
                      </span>
                    </header>

                    <ol>
                      <li
                        v-for="(step, index) in message.progress"
                        :key="step.id"
                        :class="`assistant-progress__step--${step.status}`"
                      >
                        <span class="assistant-progress__mark">
                          <svg
                            v-if="step.status === 'done'"
                            viewBox="0 0 24 24"
                            fill="none"
                          >
                            <path
                              d="M6 12.5L10 16.3L18 7.8"
                              stroke="currentColor"
                              stroke-width="2"
                              stroke-linecap="round"
                              stroke-linejoin="round"
                            />
                          </svg>
                          <span
                            v-else-if="step.status === 'working'"
                            class="assistant-progress__dot"
                          ></span>
                          <template v-else>{{ index + 1 }}</template>
                        </span>
                        <span>
                          <b>{{ step.label }}</b>
                          <small>{{ step.detail }}</small>
                        </span>
                      </li>
                    </ol>

                    <div
                      v-if="message.content"
                      class="assistant-answer__content assistant-answer__content--streaming"
                      aria-live="polite"
                      v-html="renderMarkdown(message.content)"
                    ></div>

                  </article>

                  <article
                    v-else-if="message.status === 'cancelled'"
                    class="assistant-cancelled"
                    :data-message-id="message.id"
                    :data-request-id="message.requestId"
                  >
                    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
                      <circle
                        cx="12"
                        cy="12"
                        r="8"
                        stroke="currentColor"
                        stroke-width="1.5"
                      />
                      <path
                        d="M9 9L15 15M15 9L9 15"
                        stroke="currentColor"
                        stroke-width="1.5"
                        stroke-linecap="round"
                      />
                    </svg>
                    <div class="assistant-cancelled__body">
                      <span class="assistant-cancelled__text">
                        {{ message.content }}
                      </span>
                      <div class="assistant-cancelled__actions">
                        <MessageCopyButton
                          v-if="canCopyAssistantMessage(message)"
                          :content="message.content"
                          label="复制未完成回答"
                          rich-text
                          @tooltip-hide="hideSessionTooltip"
                          @tooltip-show="showFloatingTooltip"
                        />
                        <time
                          :aria-label="formatFullMessageTime(message.createdAt)"
                          :datetime="message.createdAt"
                          @mouseenter="
                            showFloatingTooltipForEvent(
                              $event,
                              formatFullMessageTime(message.createdAt),
                            )
                          "
                          @mouseleave="hideSessionTooltip"
                        >
                          {{ formatMessageTime(message.createdAt) }}
                        </time>
                      </div>
                    </div>
                  </article>

                  <article
                    v-else-if="message.status === 'error'"
                    class="assistant-error"
                    role="alert"
                    :data-message-id="message.id"
                    :data-request-id="message.requestId"
                  >
                    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
                      <circle
                        cx="12"
                        cy="12"
                        r="8"
                        stroke="currentColor"
                        stroke-width="1.5"
                      />
                      <path
                        d="M12 7.8V12.5M12 16.1V16.2"
                        stroke="currentColor"
                        stroke-width="1.7"
                        stroke-linecap="round"
                      />
                    </svg>
                    <div>
                      <b>本次回答未完成</b>
                      <p>{{ message.content }}</p>
                      <div class="assistant-error__actions">
                        <MessageCopyButton
                          v-if="canCopyAssistantMessage(message)"
                          :content="message.content"
                          label="复制错误信息"
                          rich-text
                          @tooltip-hide="hideSessionTooltip"
                          @tooltip-show="showFloatingTooltip"
                        />
                        <time
                          :aria-label="formatFullMessageTime(message.createdAt)"
                          :datetime="message.createdAt"
                          @mouseenter="
                            showFloatingTooltipForEvent(
                              $event,
                              formatFullMessageTime(message.createdAt),
                            )
                          "
                          @mouseleave="hideSessionTooltip"
                        >
                          {{ formatMessageTime(message.createdAt) }}
                        </time>
                      </div>
                    </div>
                  </article>

                  <article
                    v-else
                    class="assistant-answer"
                    :data-message-id="message.id"
                    :data-request-id="message.requestId"
                  >
                    <div
                      v-if="assistantWorkDurationLabel(message)"
                      class="assistant-answer__worked"
                    >
                      Worked for {{ assistantWorkDurationLabel(message) }}
                    </div>
                    <div class="assistant-answer__main">
                      <div class="assistant-answer__body">
                        <div
                          class="assistant-answer__content"
                          v-html="renderMarkdown(message.content)"
                        ></div>

                        <section
                          v-if="message.citations?.length"
                          class="assistant-citations"
                        >
                          <header>
                            <h4>引用来源</h4>
                            <span>{{ message.citations.length }} 条</span>
                          </header>
                          <ul>
                            <li
                              v-for="(citation, index) in message.citations"
                              :key="citation.id"
                            >
                              <span class="assistant-citations__index">
                                {{ String(index + 1).padStart(2, '0') }}
                              </span>
                              <div>
                                <b>{{ citation.title }}</b>
                                <small v-if="formatCitationMeta(citation)">
                                  {{ formatCitationMeta(citation) }}
                                </small>
                              </div>
                            </li>
                          </ul>
                        </section>
                      </div>
                    <div
                      v-if="canCopyAssistantMessage(message)"
                      class="assistant-answer__actions"
                    >
                      <MessageCopyButton
                        :content="message.content"
                        label="复制模型回答"
                        rich-text
                        @tooltip-hide="hideSessionTooltip"
                        @tooltip-show="showFloatingTooltip"
                      />
                      <time
                        :aria-label="formatFullMessageTime(message.createdAt)"
                        :datetime="message.createdAt"
                        @mouseenter="
                          showFloatingTooltipForEvent(
                            $event,
                            formatFullMessageTime(message.createdAt),
                          )
                        "
                        @mouseleave="hideSessionTooltip"
                      >
                        {{ formatMessageTime(message.createdAt) }}
                      </time>
                    </div>
                    </div>

                  </article>
                </template>
              </div>
            </div>
              <nav
                v-if="userQuestions.length > 1"
                ref="questionRail"
                class="assistant-question-rail"
                aria-label="用户提问快速跳转"
              >
                <button
                  v-for="(question, index) in userQuestions"
                  :key="question.id"
                  type="button"
                  :data-question-id="question.id"
                  :aria-label="`跳转到提问 ${index + 1}：${question.content}`"
                  :aria-current="
                    activeUserQuestionId === question.id ? 'true' : undefined
                  "
                  :class="{
                    'assistant-question-rail__item--active':
                      activeUserQuestionId === question.id,
                  }"
                  class="assistant-question-rail__item"
                  @click="jumpToUserQuestion(question.id)"
                  @mouseenter="
                    showFloatingTooltipForEvent($event, question.content)
                  "
                  @mouseleave="hideSessionTooltip"
                />
              </nav>
              <button
                v-if="
                  distanceFromLatest > SCROLL_TO_LATEST_BUTTON_THRESHOLD &&
                  assistant.messages.length > 0
                "
                type="button"
                class="assistant-scroll-latest"
                @click="jumpToLatest"
              >
                <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
                  <path
                    d="M12 5V18M6.5 12.5L12 18L17.5 12.5"
                    stroke="currentColor"
                    stroke-width="1.7"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                  />
                </svg>
                回到底部
              </button>
            </div>

            <form class="assistant-compose" @submit.prevent="submitMessage">
              <div class="assistant-compose__box">
                <label>
                  <span class="assistant-visually-hidden">向智能助手提问</span>
                  <textarea
                    ref="composer"
                    v-model="assistant.draft"
                    rows="2"
                    placeholder="向 MES 智能助手提问，例如：请分析 AS06 备电续航下降事件"
                    aria-label="输入问题"
                    @keydown="handleComposerKeydown"
                  ></textarea>
                </label>
                <div class="assistant-compose__footer">
                  <button
                    type="submit"
                    :disabled="!assistant.canSend"
                    aria-label="发送问题"
                  >
                    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
                      <path
                        d="M4 11.5L20 4.5L14.2 20L10.8 13.2L4 11.5Z"
                        stroke="currentColor"
                        stroke-width="1.6"
                        stroke-linejoin="round"
                      />
                      <path
                        d="M10.8 13.2L20 4.5"
                        stroke="currentColor"
                        stroke-width="1.6"
                        stroke-linecap="round"
                      />
                    </svg>
                  </button>
                </div>
              </div>
              <small>分析结果供人工核查参考</small>
            </form>
          </div>
        </section>
      </div>
    </Transition>
    <div
      v-if="assistant.isOpen && sessionTooltip"
      class="assistant-floating-tooltip"
      :class="`assistant-floating-tooltip--${sessionTooltip.placement}`"
      :style="{
        left: `${sessionTooltip.left}px`,
        top: `${sessionTooltip.top}px`,
      }"
      role="tooltip"
    >
      {{ sessionTooltip.title }}
    </div>
  </Teleport>
</template>

<style scoped>
.assistant-mask {
  position: fixed;
  z-index: 100;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 32px;
  background: rgb(8 31 56 / 50%);
  backdrop-filter: blur(4px);
}

.assistant-window {
  position: relative;
  display: grid;
  width: min(1200px, 96vw);
  height: min(900px, calc(100dvh - 64px));
  grid-template-columns: 220px minmax(0, 1fr);
  overflow: hidden;
  border: 1px solid #dce6ef;
  border-radius: 14px;
  background: #fff;
  box-shadow: 0 18px 58px rgb(5 31 56 / 28%);
  transition: grid-template-columns 180ms ease;
}

.assistant-sidebar {
  display: flex;
  min-height: 0;
  min-width: 0;
  flex-direction: column;
  overflow: hidden;
  padding: 25px 18px 20px;
  border-right: 1px solid #e4eaf0;
  background: #f3f6fa;
  opacity: 1;
  transform: translateX(0);
  visibility: visible;
  transition:
    opacity 160ms ease,
    transform 160ms ease,
    visibility 0s linear;
}

.assistant-brand {
  display: flex;
  align-items: center;
  gap: 7px;
  margin-bottom: 27px;
  color: #165fa4;
  font-size: 16px;
}

.assistant-brand b {
  min-width: 0;
  flex: 1;
  font-weight: 650;
  white-space: nowrap;
}

.assistant-brand__icon {
  display: grid;
  width: 30px;
  height: 30px;
  flex: none;
  place-items: center;
}

.assistant-brand__icon svg {
  width: 28px;
  height: 28px;
}

.assistant-new-chat {
  display: flex;
  width: 100%;
  min-height: 44px;
  align-items: center;
  justify-content: center;
  gap: 10px;
  margin-bottom: 29px;
  border: 1px solid #c8d9eb;
  border-radius: 7px;
  background: #fff;
  color: #1765ae;
  font-size: 14px;
  transition:
    border-color 150ms ease,
    background 150ms ease;
}

.assistant-new-chat:hover {
  border-color: #9ebedc;
  background: #f8fbfe;
}

.assistant-new-chat svg {
  width: 18px;
  height: 18px;
}

.assistant-history-label {
  margin: 0 10px 12px;
  color: #74869a;
  font-size: 12px;
}

.assistant-history {
  min-height: 0;
  flex: 1;
  overflow-y: auto;
}

.assistant-history > p {
  margin: 0;
  padding: 0 10px;
  color: #8b99a9;
  font-size: 13px;
  line-height: 1.7;
}

.assistant-history > p button {
  margin-left: 8px;
  padding: 2px 6px;
  border: 0;
  background: transparent;
  color: #176fc5;
  font-size: 12px;
}

.assistant-history__error {
  color: #985858 !important;
}

.assistant-history__row {
  display: grid;
  min-width: 0;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: 2px;
  margin-bottom: 5px;
  border-radius: 6px;
}

.assistant-history__row:hover,
.assistant-history__row:focus-within {
  background: #eaf1f8;
}

.assistant-history__item {
  display: flex;
  width: 100%;
  min-width: 0;
  align-items: center;
  justify-content: flex-start;
  gap: 8px;
  padding: 11px 10px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #566d83;
  font-size: 13px;
  text-align: left;
}

.assistant-history__item:hover {
  background: transparent;
}

.assistant-history__item--active {
  background: #e3edf8;
  color: #1765ae;
}

.assistant-history__title {
  position: relative;
  display: block;
  min-width: 0;
  flex: 1;
  overflow: hidden;
  -webkit-mask-image: linear-gradient(
    to right,
    #000 calc(100% - 14px),
    transparent
  );
  mask-image: linear-gradient(to right, #000 calc(100% - 14px), transparent);
}

.assistant-history__title-text {
  display: block;
  width: max-content;
  max-width: none;
  overflow: visible;
  white-space: nowrap;
  transform: translateX(0);
  transition: transform 240ms ease-out;
  will-change: transform;
}

.assistant-history__title-text {
  font-size: 13px;
  font-weight: 500;
}

.assistant-history__row:hover .assistant-history__title,
.assistant-history__row:focus-within .assistant-history__title {
  -webkit-mask-image: none;
  mask-image: none;
}

.assistant-history__row:hover .assistant-history__title-text,
.assistant-history__row:focus-within .assistant-history__title-text {
  transform: translateX(var(--assistant-title-shift, 0));
  transition-duration: var(--assistant-title-duration, 1.4s);
}

.assistant-history__actions {
  display: flex;
  align-items: center;
  gap: 1px;
  padding-right: 4px;
  opacity: 0;
  transition: opacity 120ms ease;
}

.assistant-history__row:hover .assistant-history__actions,
.assistant-history__row:focus-within .assistant-history__actions {
  opacity: 1;
}

.assistant-history__actions button {
  display: grid;
  width: 25px;
  height: 25px;
  place-items: center;
  padding: 0;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: #6f8498;
}

.assistant-history__actions button:hover {
  background: #dfe9f3;
  color: #245f91;
}

.assistant-history__actions svg {
  width: 15px;
  height: 15px;
}

.assistant-history__rename {
  display: grid;
  min-width: 0;
  grid-column: 1 / -1;
  grid-template-columns: minmax(0, 1fr) auto auto;
  gap: 5px;
  padding: 7px;
  border-radius: 6px;
  background: #e8f0f8;
}

.assistant-history__rename input {
  min-width: 0;
  padding: 6px 7px;
  border: 1px solid #b8cee1;
  border-radius: 5px;
  outline: 0;
  color: #35536d;
  font-size: 12px;
}

.assistant-history__rename input:focus {
  border-color: #5f94c3;
  box-shadow: 0 0 0 2px #d6e8f7;
}

.assistant-history__rename button,
.assistant-history__more {
  border: 0;
  border-radius: 5px;
  background: #fff;
  color: #3e6d93;
  font-size: 11px;
}

.assistant-history__rename button {
  padding: 0 7px;
}

.assistant-history__more {
  width: 100%;
  margin-top: 6px;
  padding: 8px;
  background: #e9f0f7;
}

.assistant-history__rename button:disabled,
.assistant-history__more:disabled {
  opacity: 0.6;
}

.assistant-knowledge {
  display: flex;
  align-items: center;
  gap: 9px;
  margin-top: 18px;
  padding: 18px 5px 0;
  border-top: 1px solid #dce5ed;
  color: #536f89;
  font-size: 13px;
}

.assistant-knowledge svg {
  width: 20px;
  height: 20px;
  flex: none;
  color: #637e97;
}

.assistant-confirm-scrim {
  position: absolute;
  z-index: 6;
  inset: 0;
  display: grid;
  place-items: center;
  padding: 20px;
  background: rgb(20 42 62 / 24%);
}

.assistant-confirm {
  width: min(390px, 100%);
  padding: 24px;
  border-radius: 12px;
  background: #fff;
  box-shadow: 0 18px 48px rgb(16 40 62 / 22%);
}

.assistant-confirm h3 {
  margin: 0;
  color: #28465e;
  font-size: 18px;
}

.assistant-confirm p {
  margin: 12px 0 22px;
  color: #6f8395;
  font-size: 13px;
  line-height: 1.75;
}

.assistant-confirm > div {
  display: flex;
  justify-content: flex-end;
  gap: 9px;
}

.assistant-confirm button {
  padding: 8px 16px;
  border: 1px solid #d6e1ea;
  border-radius: 7px;
  background: #fff;
  color: #4c667d;
  font-size: 13px;
}

.assistant-confirm button.danger {
  border-color: #bc5b5b;
  background: #b85252;
  color: #fff;
}

.assistant-confirm button:disabled {
  opacity: 0.6;
}

.assistant-main {
  position: relative;
  display: grid;
  min-width: 0;
  min-height: 0;
  grid-template-rows: auto minmax(0, 1fr) auto;
  --assistant-column-gutter: clamp(56px, 6vw, 72px);
  --assistant-column-max: 960px;
  --assistant-scrollbar-width: 0px;
}

.assistant-main__header {
  display: flex;
  min-height: 76px;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
  padding: 16px 27px;
  border-bottom: 1px solid #edf1f5;
}

.assistant-main__title {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 12px;
}

.assistant-main__title > div {
  min-width: 0;
}

.assistant-main__title h2 {
  max-width: min(680px, 62vw);
  margin: 0;
  overflow: hidden;
  color: #243f57;
  font-size: 18px;
  font-weight: 650;
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.assistant-main__title h2[tabindex] {
  cursor: help;
}

.assistant-history-toggle {
  display: grid;
  width: 32px;
  height: 32px;
  flex: none;
  place-items: center;
  padding: 0;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: #687684;
  transition:
    background 120ms ease,
    color 120ms ease;
}

.assistant-history-toggle:hover {
  background: #e7eef5;
  color: #425a6f;
}

.assistant-history-toggle svg {
  width: 20px;
  height: 20px;
}

.assistant-sidebar-toggle {
  width: 28px;
  height: 28px;
  margin-right: -3px;
  color: #6f7f8e;
}

.assistant-sidebar-toggle svg {
  width: 19px;
  height: 19px;
}

.assistant-close {
  display: grid;
  width: 36px;
  height: 36px;
  flex: none;
  place-items: center;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: #607589;
}

.assistant-close:hover {
  background: #f1f5f9;
  color: #294e6c;
}

.assistant-close svg {
  width: 23px;
  height: 23px;
}

.assistant-content-shell {
  position: relative;
  display: flex;
  min-height: 0;
}

.assistant-content {
  width: 100%;
  min-height: 0;
  min-width: 0;
  overflow-y: auto;
  padding: 28px var(--assistant-column-gutter) 30px;
  scrollbar-color: #bdcbd8 transparent;
  scrollbar-width: thin;
}

.assistant-question-rail {
  position: absolute;
  z-index: 3;
  top: 50%;
  left: 10px;
  display: grid;
  max-height: calc(100% - 48px);
  gap: 8px;
  overflow-y: auto;
  padding: 4px;
  scrollbar-width: none;
  transform: translateY(-50%);
}

.assistant-question-rail::-webkit-scrollbar {
  display: none;
}

.assistant-question-rail__item {
  width: 16px;
  height: 3px;
  padding: 0;
  border: 0;
  border-radius: 999px;
  background: #c9c9c9;
  transition:
    width 120ms ease,
    background 120ms ease;
}

.assistant-question-rail__item:hover {
  width: 18px;
  background: #858b91;
}

.assistant-question-rail__item--active {
  width: 18px;
  background: #5f666d;
}

.assistant-scroll-latest {
  position: absolute;
  z-index: 2;
  right: calc(var(--assistant-column-gutter) + 12px);
  bottom: 18px;
  display: inline-flex;
  min-height: 32px;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  border: 1px solid #cbdbeb;
  border-radius: 999px;
  background: rgb(255 255 255 / 96%);
  box-shadow: 0 5px 18px rgb(30 69 102 / 14%);
  color: #3d7099;
  font-size: 12px;
}

.assistant-scroll-latest:hover {
  border-color: #9fbdd6;
  background: #f9fcff;
  color: #235f90;
}

.assistant-scroll-latest svg {
  width: 16px;
  height: 16px;
}

.assistant-floating-tooltip {
  position: fixed;
  z-index: 112;
  width: max-content;
  max-width: min(520px, calc(100vw - 24px));
  padding: 9px 14px;
  border: 0;
  border-radius: 12px;
  background: #202020;
  box-shadow: 0 8px 24px rgb(0 0 0 / 24%);
  color: #fff;
  font-size: 13px;
  font-weight: 500;
  line-height: 1.4;
  overflow-wrap: anywhere;
  pointer-events: none;
  text-align: center;
  white-space: normal;
}

.assistant-floating-tooltip--above {
  transform: translateY(-100%);
}

.assistant-session-notice {
  display: flex;
  width: min(100%, var(--assistant-column-max));
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin: 0 auto 18px;
  padding: 10px 13px;
  border: 1px solid #eed5d5;
  border-radius: 7px;
  background: #fff8f8;
  color: #8a5353;
  font-size: 12px;
}

.assistant-session-notice button {
  border: 0;
  background: transparent;
  color: #885454;
  font-size: 12px;
}

.assistant-message-loading {
  width: min(100%, var(--assistant-column-max));
  margin: 34px auto;
  color: #8294a5;
  font-size: 13px;
  text-align: center;
}

.assistant-load-older {
  display: block;
  margin: 0 auto 22px;
  padding: 7px 14px;
  border: 1px solid #dbe6ef;
  border-radius: 999px;
  background: #f8fafc;
  color: #5b7891;
  font-size: 12px;
}

.assistant-load-older:disabled {
  opacity: 0.6;
}

.assistant-welcome {
  width: min(100%, var(--assistant-column-max));
  margin: 34px auto 0;
  text-align: center;
  transition: width 180ms ease;
}

.assistant-welcome__icon {
  display: inline-grid;
  width: 64px;
  height: 64px;
  place-items: center;
  border-radius: 18px;
  background: #dcecff;
  color: #1b73cb;
}

.assistant-welcome__icon svg {
  width: 36px;
  height: 36px;
}

.assistant-welcome h3 {
  margin: 24px 0 11px;
  color: #203b54;
  font-size: 28px;
  font-weight: 650;
  letter-spacing: -0.3px;
}

.assistant-welcome > p {
  margin: 0;
  color: #74879b;
  font-size: 14px;
  line-height: 1.8;
}

.assistant-prompts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
  margin-top: 33px;
  text-align: left;
}

.assistant-prompt {
  position: relative;
  display: grid;
  min-height: 92px;
  grid-template-columns: 28px minmax(0, 1fr);
  align-items: center;
  gap: 10px;
  padding: 18px 32px 18px 16px;
  border: 1px solid #e1e9f1;
  border-radius: 9px;
  background: #fff;
  color: #2e5577;
  text-align: left;
  transition:
    border-color 150ms ease,
    box-shadow 150ms ease,
    transform 150ms ease;
}

.assistant-prompt:hover {
  border-color: #a9c7e1;
  box-shadow: 0 8px 22px rgb(32 80 118 / 8%);
  transform: translateY(-1px);
}

.assistant-prompt__icon {
  display: grid;
  width: 28px;
  height: 28px;
  place-items: center;
}

.assistant-prompt__icon svg {
  width: 24px;
  height: 24px;
}

.assistant-prompt__copy {
  display: grid;
  gap: 7px;
  min-width: 0;
}

.assistant-prompt__copy b {
  color: #294e6d;
  font-size: 14px;
  font-weight: 600;
}

.assistant-prompt__copy > span {
  color: #7b8e9f;
  font-size: 13px;
  line-height: 1.65;
}

.assistant-prompt__arrow {
  position: absolute;
  top: 12px;
  right: 12px;
  width: 15px;
  height: 15px;
  color: #8cabc4;
}

.assistant-conversation {
  width: min(100%, var(--assistant-column-max));
  margin: 0 auto;
  padding-bottom: 8px;
  transition: width 180ms ease;
}

.assistant-user-message {
  display: flex;
  justify-content: flex-end;
  margin: 2px 0 28px;
}

.assistant-user-message__body {
  display: grid;
  max-width: min(72%, 580px);
  min-width: 0;
  justify-items: end;
}

.assistant-user-message__body p {
  margin: 0;
  padding: 8px 12px;
  border-radius: 18px;
  background: #f0f5fa;
  color: #38546c;
  font-size: 13px;
  line-height: 1.7;
  text-align: left;
  white-space: pre-wrap;
  word-break: break-word;
}

.assistant-user-message__actions {
  display: flex;
  min-height: 26px;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
  margin-top: 3px;
  opacity: 0;
  pointer-events: none;
  transition: opacity 120ms ease;
}

.assistant-user-message:hover .assistant-user-message__actions,
.assistant-user-message:focus-within .assistant-user-message__actions,
.assistant-answer:hover .assistant-answer__actions,
.assistant-answer:focus-within .assistant-answer__actions,
.assistant-cancelled:hover .assistant-cancelled__actions,
.assistant-cancelled:focus-within .assistant-cancelled__actions,
.assistant-error:hover .assistant-error__actions,
.assistant-error:focus-within .assistant-error__actions {
  opacity: 1;
  pointer-events: auto;
}

.assistant-progress {
  width: 100%;
  margin: 4px 0 28px;
}

.assistant-progress > header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
  color: #236aa7;
}

.assistant-progress__title {
  display: flex;
  align-items: center;
  gap: 11px;
}

.assistant-progress__title b {
  font-size: 16px;
  font-weight: 650;
}

.assistant-spinner {
  display: grid;
  width: 24px;
  height: 24px;
  place-items: center;
  color: #347eb8;
}

.assistant-spinner svg {
  width: 22px;
  height: 22px;
  animation: assistant-spin 1.4s linear infinite;
}

.assistant-progress ol {
  display: grid;
  gap: 0;
  margin: 23px 0 0 10px;
  padding: 0;
  list-style: none;
}

.assistant-progress li {
  position: relative;
  display: flex;
  gap: 13px;
  margin-left: 1px;
  padding: 0 0 20px 23px;
  border-left: 1px solid #dce6ef;
  color: #8b9aa8;
}

.assistant-progress li:last-child {
  border-left-color: transparent;
}

.assistant-progress__mark {
  position: absolute;
  top: 0;
  left: -10px;
  display: grid;
  width: 20px;
  height: 22px;
  place-items: center;
  background: #fff;
  color: #8798a8;
  font-size: 10px;
  font-style: normal;
}

.assistant-progress__mark svg {
  width: 19px;
  height: 19px;
  color: #3d8a70;
}

.assistant-progress__dot {
  width: 8px;
  height: 8px;
  border: 2px solid #f3f7fb;
  border-radius: 50%;
  background: #2776b5;
  box-shadow: 0 0 0 1px #2776b5;
}

.assistant-progress li > span:last-child {
  display: grid;
  gap: 6px;
}

.assistant-progress li b {
  color: #657b8e;
  font-size: 13px;
  font-weight: 600;
}

.assistant-progress li small {
  color: #8d9dab;
  font-size: 12px;
  line-height: 1.7;
}

.assistant-progress__step--working b {
  color: #246fae;
}

.assistant-progress__step--working small {
  color: #68839a;
}

.assistant-progress__step--done b {
  color: #4c7566;
}

.assistant-cancelled {
  display: flex;
  align-items: center;
  gap: 9px;
  margin: 8px 0 26px;
  padding: 13px 16px;
  border: 1px solid #e3e9ef;
  border-radius: 8px;
  background: #f7f9fb;
  color: #778a9c;
  font-size: 13px;
  white-space: pre-wrap;
}

.assistant-cancelled > svg {
  width: 19px;
  height: 19px;
  flex: none;
}

.assistant-cancelled__body {
  min-width: 0;
  flex: 1;
}

.assistant-cancelled__text {
  display: block;
  white-space: pre-wrap;
}

.assistant-cancelled__actions {
  display: flex;
  min-height: 26px;
  align-items: center;
  justify-content: flex-start;
  gap: 6px;
  margin-top: 6px;
  opacity: 0;
  pointer-events: none;
  transition: opacity 120ms ease;
}

.assistant-error {
  display: flex;
  align-items: flex-start;
  gap: 11px;
  margin: 8px 0 26px;
  padding: 14px 16px;
  border: 1px solid #efd7d7;
  border-radius: 8px;
  background: #fff8f8;
  color: #8a4d4d;
  font-size: 13px;
  line-height: 1.75;
}

.assistant-error > svg {
  width: 20px;
  height: 20px;
  flex: none;
  margin-top: 1px;
}

.assistant-error b {
  display: block;
  color: #743b3b;
  font-size: 13px;
  font-weight: 650;
}

.assistant-error p {
  margin: 5px 0 0;
  white-space: pre-wrap;
}

.assistant-error > div {
  min-width: 0;
  flex: 1;
}

.assistant-error__actions {
  display: flex;
  min-height: 26px;
  align-items: center;
  justify-content: flex-start;
  gap: 6px;
  margin-top: 6px;
  opacity: 0;
  pointer-events: none;
  transition: opacity 120ms ease;
}

.assistant-answer {
  display: block;
  margin-bottom: 34px;
  color: #516a82;
  font-size: 14px;
  line-height: 1.9;
}

.assistant-answer__worked {
  margin: 0 0 8px;
  color: #8c969f;
  font-size: 14px;
  font-weight: 400;
  line-height: 1.5;
}

.assistant-answer__content--streaming {
  margin: 16px 0 14px !important;
  padding: 14px 16px;
  border: 1px solid #e3ebf2;
  border-radius: 8px;
  background: #fbfcfd;
}

.assistant-answer__main {
  width: 100%;
  min-width: 0;
}

.assistant-answer__body {
  width: 100%;
  min-width: 0;
  padding: 0;
  border: 0;
  border-radius: 0;
  background: transparent;
  box-shadow: none;
}

.assistant-answer__actions {
  display: flex;
  min-height: 26px;
  align-items: center;
  justify-content: flex-start;
  gap: 6px;
  margin-top: 2px;
  padding-left: 2px;
  opacity: 0;
  pointer-events: none;
  transition: opacity 120ms ease;
}

.assistant-user-message__actions time,
.assistant-cancelled__actions time,
.assistant-error__actions time,
.assistant-answer__actions time {
  color: #8b97a3;
  cursor: help;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  line-height: 1;
  user-select: none;
}

.assistant-answer__content :deep(> :first-child) {
  margin-top: 0;
}

.assistant-answer__content :deep(h1),
.assistant-answer__content :deep(h2),
.assistant-answer__content :deep(h3),
.assistant-answer__content :deep(h4),
.assistant-answer__content :deep(h5),
.assistant-answer__content :deep(h6) {
  margin: 23px 0 11px;
  color: #203b54;
  font-weight: 650;
  line-height: 1.5;
}

.assistant-answer__content :deep(h1) {
  font-size: 23px;
}

.assistant-answer__content :deep(h2) {
  font-size: 20px;
}

.assistant-answer__content :deep(h3) {
  font-size: 18px;
}

.assistant-answer__content :deep(h4),
.assistant-answer__content :deep(h5),
.assistant-answer__content :deep(h6) {
  font-size: 15px;
}

.assistant-answer__content :deep(p) {
  margin: 0 0 12px;
}

.assistant-answer__content :deep(ul),
.assistant-answer__content :deep(ol) {
  display: grid;
  gap: 7px;
  margin: 10px 0 14px;
  padding-left: 22px;
}

.assistant-answer__content :deep(li)::marker {
  color: #3d84bf;
}

.assistant-answer__content :deep(blockquote) {
  margin: 14px 0;
  padding: 9px 14px;
  border-left: 3px solid #84acd0;
  background: #f5f8fb;
  color: #60788c;
}

.assistant-answer__content :deep(code) {
  padding: 2px 5px;
  border-radius: 4px;
  background: #eef3f7;
  color: #315873;
  font-family: 'Cascadia Code', Consolas, monospace;
  font-size: 0.92em;
}

.assistant-answer__content :deep(pre) {
  overflow-x: auto;
  margin: 14px 0;
  padding: 13px 15px;
  border-radius: 7px;
  background: #f1f5f8;
}

.assistant-answer__content :deep(pre code) {
  padding: 0;
  background: transparent;
}

.assistant-answer__content :deep(a) {
  color: #176fc5;
  text-decoration: underline;
  text-underline-offset: 2px;
}

.assistant-answer__content :deep(.assistant-table-scroll) {
  max-width: 100%;
  overflow-x: auto;
  margin: 14px 0;
  padding-bottom: 2px;
  scrollbar-color: #b8c9d8 transparent;
  scrollbar-width: thin;
}

.assistant-answer__content :deep(.assistant-table-scroll:focus-visible) {
  border-radius: 4px;
  outline: 2px solid #6ba2d1;
  outline-offset: 2px;
}

.assistant-answer__content :deep(table) {
  width: max-content;
  min-width: 100%;
  margin: 0;
  border-collapse: collapse;
  font-size: 13px;
  line-height: 1.65;
}

.assistant-answer__content :deep(th),
.assistant-answer__content :deep(td) {
  padding: 8px 10px;
  border: 1px solid #dce6ee;
  text-align: left;
  vertical-align: top;
}

.assistant-answer__content :deep(th) {
  background: #f3f7fa;
  color: #294b66;
  font-weight: 650;
  white-space: nowrap;
}

.assistant-answer__content :deep(th[align='right']),
.assistant-answer__content :deep(td[align='right']) {
  text-align: right;
}

.assistant-answer__content :deep(th[align='center']),
.assistant-answer__content :deep(td[align='center']) {
  text-align: center;
}

.assistant-citations h4 {
  margin: 0 0 9px;
  color: #294b66;
  font-size: 15px;
  font-weight: 650;
}

.assistant-citations {
  margin-top: 30px;
  padding-top: 20px;
  border-top: 1px solid #e5ecf2;
}

.assistant-citations > header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.assistant-citations > header span {
  color: #8a9baa;
  font-size: 12px;
}

.assistant-citations ul {
  display: grid;
  gap: 9px;
  margin: 11px 0 0;
  padding: 0;
  list-style: none;
}

.assistant-citations li {
  display: flex;
  align-items: flex-start;
  gap: 11px;
  padding: 13px;
  border-radius: 7px;
  background: #f3f6fa;
}

.assistant-citations__index {
  display: grid;
  width: 25px;
  height: 25px;
  flex: none;
  place-items: center;
  border-radius: 5px;
  background: #e5eef7;
  color: #47749b;
  font-size: 11px;
  font-weight: 650;
}

.assistant-citations li > div {
  min-width: 0;
}

.assistant-citations b {
  display: block;
  color: #3a5b75;
  font-size: 13px;
  font-weight: 600;
}

.assistant-citations small {
  display: block;
  margin-top: 5px;
  color: #8a9aa9;
  font-size: 12px;
  line-height: 1.6;
}

.assistant-compose {
  padding:
    8px
    calc(var(--assistant-column-gutter) + var(--assistant-scrollbar-width))
    12px
    var(--assistant-column-gutter);
  background: #fff;
}

.assistant-compose__box {
  width: min(100%, var(--assistant-column-max));
  margin: 0 auto;
  padding: 9px 12px 7px;
  border: 1px solid #ccdaea;
  border-radius: 16px;
  background: #fff;
  transition:
    border-color 150ms ease,
    box-shadow 150ms ease,
    width 180ms ease;
}

.assistant-compose__box:focus-within {
  border-color: #74a6d6;
  box-shadow: 0 0 0 3px #edf5fc;
}

.assistant-compose label {
  display: block;
}

.assistant-compose textarea {
  width: 100%;
  height: 48px;
  min-height: 48px;
  max-height: 132px;
  overflow-y: hidden;
  resize: none;
  padding: 2px 4px;
  border: 0;
  outline: 0;
  background: transparent;
  color: #304d66;
  font-size: 14px;
  line-height: 1.8;
}

.assistant-compose textarea::placeholder {
  color: #92a1ae;
}

.assistant-compose__footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 14px;
  color: #8b9aa9;
  font-size: 12px;
}

.assistant-compose__footer button {
  display: grid;
  width: 36px;
  height: 32px;
  flex: none;
  place-items: center;
  border: 0;
  border-radius: 6px;
  background: #176fc5;
  color: #fff;
  transition:
    background 150ms ease,
    opacity 150ms ease;
}

.assistant-compose__footer button:hover:not(:disabled) {
  background: #0b5eae;
}

.assistant-compose__footer button:disabled {
  background: #9bc1e4;
  cursor: default;
  opacity: 0.7;
}

.assistant-compose__footer button svg {
  width: 20px;
  height: 20px;
}

.assistant-compose > small {
  display: block;
  width: min(100%, var(--assistant-column-max));
  margin: 7px auto 0;
  color: #8b9aa9;
  font-size: 12px;
  text-align: center;
}

.assistant-visually-hidden {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  clip-path: inset(50%);
  white-space: nowrap;
}

.assistant-modal-enter-active,
.assistant-modal-leave-active {
  transition: opacity 180ms ease;
}

.assistant-modal-enter-active .assistant-window,
.assistant-modal-leave-active .assistant-window {
  transition: transform 180ms ease;
}

.assistant-modal-enter-from,
.assistant-modal-leave-to {
  opacity: 0;
}

.assistant-modal-enter-from .assistant-window,
.assistant-modal-leave-to .assistant-window {
  transform: translateY(10px) scale(0.985);
}

@keyframes assistant-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (min-width: 1025px) {
  .assistant-window--sidebar-collapsed {
    grid-template-columns: 0 minmax(0, 1fr);
  }

  .assistant-window--sidebar-collapsed .assistant-sidebar {
    border-right-width: 0;
    opacity: 0;
    pointer-events: none;
    transform: translateX(-10px);
    visibility: hidden;
    transition:
      opacity 160ms ease,
      transform 160ms ease,
      visibility 0s linear 160ms;
  }
}

@media (max-height: 720px) {
  .assistant-content {
    padding-top: 19px;
  }

  .assistant-welcome {
    margin-top: 4px;
  }

  .assistant-welcome__icon {
    width: 54px;
    height: 54px;
  }

  .assistant-welcome__icon svg {
    width: 30px;
    height: 30px;
  }

  .assistant-welcome h3 {
    margin-top: 17px;
    font-size: 24px;
  }

  .assistant-prompts {
    margin-top: 21px;
  }

  .assistant-prompt {
    min-height: 78px;
    padding-top: 12px;
    padding-bottom: 12px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .assistant-window,
  .assistant-sidebar,
  .assistant-prompt,
  .assistant-compose__box,
  .assistant-user-message__actions,
  .assistant-answer__actions,
  .assistant-cancelled__actions,
  .assistant-error__actions {
    transition: none;
  }

  .assistant-spinner svg {
    animation-duration: 3s;
  }

  .assistant-modal-enter-active,
  .assistant-modal-leave-active,
  .assistant-modal-enter-active .assistant-window,
  .assistant-modal-leave-active .assistant-window {
    transition-duration: 1ms;
  }
}
</style>
