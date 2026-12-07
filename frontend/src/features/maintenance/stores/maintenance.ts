import { computed, reactive, ref } from 'vue'
import { defineStore } from 'pinia'
import { ApiError } from '@/api'
import {
  getLatestMaintenanceScan,
  getMaintenanceEvent,
  listMaintenanceEvents,
  reviewMaintenanceEvent,
  streamMaintenanceEvents,
  triggerMaintenanceScan,
} from '@/api/modules/maintenance'
import {
  equipmentTypeLabels,
  eventSourceLabels,
  type MaintenanceEvent,
  type MaintenanceFilters,
  type MaintenanceScan,
  type MaintenanceTab,
  type ReviewOutcome,
} from '../types'

const DEFAULT_FILTERS: MaintenanceFilters = {
  siteId: 'all',
  equipmentType: 'all',
  keyword: '',
}

function errorMessage(error: unknown): string {
  return error instanceof Error && error.message
    ? error.message
    : '维护服务请求失败，请稍后重试'
}

function eventLoadErrorMessage(error: unknown): string {
  if (
    error instanceof ApiError &&
    (error.status === 502 ||
      error.status === 503 ||
      error.status === 504 ||
      error.code === 'ERR_NETWORK')
  ) {
    return '后端go服务未启动'
  }
  if (
    error instanceof Error &&
    /network error|econnrefused|connection refused/i.test(error.message)
  ) {
    return '后端go服务未启动'
  }
  return errorMessage(error)
}

export const useMaintenanceStore = defineStore('maintenance', () => {
  const events = ref<MaintenanceEvent[]>([])
  const activeTab = ref<MaintenanceTab>('pending')
  const selectedEventId = ref<string | null>(null)
  const notice = ref<string | null>(null)
  const filters = reactive<MaintenanceFilters>({ ...DEFAULT_FILTERS })
  const loading = ref(false)
  const detailLoading = ref(false)
  const detailError = ref<string | null>(null)
  const loadError = ref<string | null>(null)
  const scanStatus = ref<MaintenanceScan | null>(null)
  const scanStatusError = ref(false)
  const streamError = ref<string | null>(null)
  const triggeringScan = ref(false)
  const reviewingEventId = ref<string | null>(null)
  const reviewError = ref<string | null>(null)
  const revision = ref(0)

  let noticeTimer: ReturnType<typeof setTimeout> | undefined
  let newEventTimer: ReturnType<typeof setTimeout> | undefined
  let streamController: AbortController | undefined
  let detailController: AbortController | undefined
  let streamActive = false
  let reconnectDelay = 1000
  let receivedSnapshotForConnection = false
  const newPendingIds = new Set<string>()

  const pendingCount = computed(
    () => events.value.filter((event) => event.status === 'pending').length,
  )

  const confirmedCount = computed(
    () => events.value.filter((event) => event.status === 'confirmed').length,
  )

  const healthCounts = computed(() => {
    const counts = { watch: 0, inspect: 0, insufficient_data: 0 }
    for (const event of events.value) {
      counts[event.healthLevel] += 1
    }
    return counts
  })

  const selectedEvent = computed(
    () =>
      events.value.find((event) => event.id === selectedEventId.value) ?? null,
  )

  const siteOptions = computed(() => {
    const sitesById = new Map<string, string>()

    for (const event of events.value) {
      if (!sitesById.has(event.siteId)) {
        sitesById.set(event.siteId, event.siteName)
      }
    }

    return Array.from(sitesById, ([value, name]) => ({
      value,
      label: `${value} · ${name}`,
    })).sort((left, right) =>
      left.value.localeCompare(right.value, 'zh-CN', {
        numeric: true,
        sensitivity: 'base',
      }),
    )
  })

  const filteredEvents = computed(() => {
    const keyword = filters.keyword.trim().toLocaleLowerCase('zh-CN')

    return events.value
      .filter((event) => event.status === activeTab.value)
      .filter(
        (event) => filters.siteId === 'all' || event.siteId === filters.siteId,
      )
      .filter(
        (event) =>
          filters.equipmentType === 'all' ||
          event.equipmentType === filters.equipmentType,
      )
      .filter((event) => {
        if (!keyword) {
          return true
        }

        const searchableText = [
          event.id,
          event.siteId,
          event.siteName,
          event.equipmentName,
          event.eventTitle,
          equipmentTypeLabels[event.equipmentType],
          eventSourceLabels[event.eventSource],
        ]
          .join(' ')
          .toLocaleLowerCase('zh-CN')

        return searchableText.includes(keyword)
      })
      .slice()
      .sort(
        (left, right) =>
          new Date(right.triggeredAt).getTime() -
          new Date(left.triggeredAt).getTime(),
      )
  })

  function showNotice(message: string) {
    notice.value = message
    if (noticeTimer) {
      clearTimeout(noticeTimer)
    }
    noticeTimer = setTimeout(() => {
      notice.value = null
    }, 3200)
  }

  async function load() {
    if (loading.value) {
      return
    }

    loading.value = true
    loadError.value = null
    scanStatusError.value = false

    const [eventsResult, scanResult] = await Promise.allSettled([
      listMaintenanceEvents(),
      getLatestMaintenanceScan(),
    ])

    if (eventsResult.status === 'fulfilled') {
      events.value = eventsResult.value.items
    } else {
      loadError.value = eventLoadErrorMessage(eventsResult.reason)
    }

    if (scanResult.status === 'fulfilled') {
      scanStatus.value = scanResult.value
    } else {
      scanStatusError.value = true
    }
    loading.value = false
  }

  async function start() {
    await load()
    connectStream()
  }

  function connectStream() {
    if (streamActive) {
      return
    }
    streamActive = true
    reconnectDelay = 1000
    void runStreamLoop()
  }

  async function runStreamLoop() {
    while (streamActive) {
      streamController = new AbortController()
      receivedSnapshotForConnection = false
      try {
        streamError.value = null
        await streamMaintenanceEvents({
          signal: streamController.signal,
          onEvent(event) {
            if (event.type === 'snapshot') {
              const previous = new Map(
                events.value.map((item) => [item.id, item]),
              )
              events.value = event.data.items.map((item) => {
                const existing = previous.get(item.id)
                if (!existing) {
                  return item
                }
                return {
                  ...existing,
                  ...item,
                  detectorTrend:
                    item.detectorTrend ?? existing.detectorTrend,
                  backupTrend:
                    item.backupTrend ?? existing.backupTrend,
                } as MaintenanceEvent
              })
              scanStatus.value = event.data.scan
              scanStatusError.value = false
              loadError.value = null
              revision.value = event.data.revision
              receivedSnapshotForConnection = true
              newPendingIds.clear()
              return
            }
            if (event.type === 'event.upserted') {
              const previous = events.value.find(
                (item) => item.id === event.event.id,
              )
              replaceEvent(event.event)
              if (
                receivedSnapshotForConnection &&
                event.event.status === 'pending' &&
                (!previous || previous.status !== 'pending')
              ) {
                newPendingIds.add(event.event.id)
                scheduleNewEventNotice()
              }
              return
            }
            scanStatus.value = event.scan
            scanStatusError.value = false
          },
        })
      } catch (error) {
        if (!streamActive || streamController.signal.aborted) {
          return
        }
        streamError.value = errorMessage(error)
      }

      if (!streamActive) {
        return
      }
      await delay(reconnectDelay)
      reconnectDelay = Math.min(reconnectDelay * 2, 30_000)
    }
  }

  function stopStream() {
    streamActive = false
    streamController?.abort()
    streamController = undefined
    if (newEventTimer) {
      clearTimeout(newEventTimer)
      newEventTimer = undefined
    }
    newPendingIds.clear()
  }

  function scheduleNewEventNotice() {
    if (newEventTimer) {
      clearTimeout(newEventTimer)
    }
    newEventTimer = setTimeout(() => {
      const count = newPendingIds.size
      newPendingIds.clear()
      newEventTimer = undefined
      if (count > 0) {
        showNotice(`新增 ${count} 条待处理维护事件`)
      }
    }, 500)
  }

  function setActiveTab(tab: MaintenanceTab) {
    activeTab.value = tab
  }

  function resetFilters() {
    Object.assign(filters, DEFAULT_FILTERS)
  }

  async function openEvent(eventId: string) {
    reviewError.value = null
    detailError.value = null
    selectedEventId.value = eventId
    detailController?.abort()
    detailController = new AbortController()
    detailLoading.value = true
    try {
      const detail = await getMaintenanceEvent(eventId)
      replaceEvent(detail)
    } catch (error) {
      if (!detailController.signal.aborted) {
        detailError.value = errorMessage(error)
      }
    } finally {
      if (selectedEventId.value === eventId) {
        detailLoading.value = false
      }
    }
  }

  function closeEvent() {
    detailController?.abort()
    detailController = undefined
    selectedEventId.value = null
    detailLoading.value = false
    detailError.value = null
    reviewError.value = null
  }

  function replaceEvent(updated: MaintenanceEvent) {
    const index = events.value.findIndex((event) => event.id === updated.id)
    if (index < 0) {
      events.value.push(updated)
      return
    }
    const previous = events.value[index]!
    const merged = {
      ...previous,
      ...updated,
      detectorTrend:
        updated.detectorTrend ?? previous.detectorTrend,
      backupTrend:
        updated.backupTrend ?? previous.backupTrend,
    } as MaintenanceEvent
    events.value[index] = merged
  }

  async function submitReview(
    eventId: string,
    outcome: ReviewOutcome,
    comment: string,
  ): Promise<boolean> {
    const event = events.value.find((item) => item.id === eventId)
    if (!event || event.status !== 'pending' || reviewingEventId.value) {
      return false
    }

    reviewingEventId.value = eventId
    reviewError.value = null
    try {
      const updated = await reviewMaintenanceEvent(
        eventId,
        outcome,
        comment.trim(),
      )
      replaceEvent(updated)
      closeEvent()
      showNotice('人工审核已提交，事件已归档')
      return true
    } catch (error) {
      reviewError.value = errorMessage(error)
      return false
    } finally {
      reviewingEventId.value = null
    }
  }

  async function updateReview(
    eventId: string,
    outcome: ReviewOutcome,
    comment: string,
  ): Promise<boolean> {
    const event = events.value.find((item) => item.id === eventId)
    if (
      !event ||
      event.status !== 'confirmed' ||
      !event.review ||
      reviewingEventId.value
    ) {
      return false
    }

    reviewingEventId.value = eventId
    reviewError.value = null
    try {
      const updated = await reviewMaintenanceEvent(
        eventId,
        outcome,
        comment.trim(),
      )
      replaceEvent(updated)
      showNotice('已确认审核记录已更新')
      return true
    } catch (error) {
      reviewError.value = errorMessage(error)
      return false
    } finally {
      reviewingEventId.value = null
    }
  }

  async function runScan() {
    if (triggeringScan.value) {
      return
    }
    triggeringScan.value = true
    scanStatusError.value = false
    try {
      const result = await triggerMaintenanceScan()
      scanStatus.value = result.scan
      if (result.started) {
        showNotice('维护分析已启动')
      } else {
        showNotice('当前批次已是最新结果')
      }
    } catch (error) {
      scanStatusError.value = true
      showNotice(errorMessage(error))
    } finally {
      triggeringScan.value = false
    }
  }

  function clearReviewError() {
    reviewError.value = null
  }

  return {
    events,
    activeTab,
    selectedEventId,
    selectedEvent,
    notice,
    filters,
    loading,
    detailLoading,
    detailError,
    loadError,
    scanStatus,
    scanStatusError,
    streamError,
    triggeringScan,
    reviewingEventId,
    reviewError,
    revision,
    pendingCount,
    confirmedCount,
    healthCounts,
    siteOptions,
    filteredEvents,
    load,
    start,
    stopStream,
    setActiveTab,
    resetFilters,
    openEvent,
    closeEvent,
    submitReview,
    updateReview,
    runScan,
    clearReviewError,
  }
})

function delay(milliseconds: number) {
  return new Promise<void>((resolve) => setTimeout(resolve, milliseconds))
}
