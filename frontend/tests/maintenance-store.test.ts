import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { ApiError } from '../src/api'
import type { MaintenanceEvent } from '../src/features/maintenance/types'
import { createMaintenanceEventFixtures } from './fixtures/maintenanceEvents'

const maintenanceApi = vi.hoisted(() => ({
  listMaintenanceEvents: vi.fn(),
  getMaintenanceEvent: vi.fn(),
  reviewMaintenanceEvent: vi.fn(),
  getLatestMaintenanceScan: vi.fn(),
  triggerMaintenanceScan: vi.fn(),
  streamMaintenanceEvents: vi.fn(() => new Promise(() => undefined)),
}))

vi.mock('@/api/modules/maintenance', () => maintenanceApi)

import { useMaintenanceStore } from '../src/features/maintenance/stores/maintenance'

const pendingEvent = createMaintenanceEventFixtures().find(
  (event) => event.status === 'pending',
) as MaintenanceEvent
const confirmedEvent = createMaintenanceEventFixtures().find(
  (event) => event.status === 'confirmed',
) as MaintenanceEvent

const successfulScan = {
  batchId: 'batch-20261204',
  status: 'ready' as const,
  startedAt: '2026-12-04T00:10:00+08:00',
  finishedAt: '2026-12-04T00:11:20+08:00',
  error: null,
  isStale: false,
  eventCount: 0,
}

const counts = {
  pending: 0,
  confirmed: 0,
  watch: 0,
  inspect: 0,
  insufficient_data: 0,
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  maintenanceApi.getLatestMaintenanceScan.mockResolvedValue(successfulScan)
})

describe('maintenance store', () => {
  it('starts empty and loads events from the Go service', async () => {
    maintenanceApi.listMaintenanceEvents.mockResolvedValue({
      items: [pendingEvent, confirmedEvent],
      counts: { ...counts, pending: 1, confirmed: 1 },
    })
    const store = useMaintenanceStore()

    expect(store.events).toHaveLength(0)
    await store.load()

    expect(maintenanceApi.listMaintenanceEvents).toHaveBeenCalledOnce()
    expect(store.events).toHaveLength(2)
    expect(store.pendingCount).toBe(1)
    expect(store.confirmedCount).toBe(1)
    expect(store.scanStatus?.status).toBe('ready')
    expect(store.loadError).toBeNull()
  })

  it('does not fall back to demo data when the event request fails', async () => {
    maintenanceApi.listMaintenanceEvents.mockRejectedValue(
      new Error('本地 Go 服务不可用'),
    )
    const store = useMaintenanceStore()

    await store.load()

    expect(store.events).toHaveLength(0)
    expect(store.loadError).toBe('本地 Go 服务不可用')
    expect(store.scanStatus?.status).toBe('ready')
  })

  it('reports a missing local Go service for proxy 502 responses', async () => {
    maintenanceApi.listMaintenanceEvents.mockRejectedValue(
      new ApiError('Request failed with status code 502', { status: 502 }),
    )
    maintenanceApi.getLatestMaintenanceScan.mockRejectedValue(
      new ApiError('Request failed with status code 502', { status: 502 }),
    )
    const store = useMaintenanceStore()

    await store.load()

    expect(store.loadError).toBe('后端go服务未启动')
    expect(store.scanStatusError).toBe(true)
  })

  it('keeps events available when only scan status fails', async () => {
    maintenanceApi.listMaintenanceEvents.mockResolvedValue({
      items: [pendingEvent],
      counts: { ...counts, pending: 1 },
    })
    maintenanceApi.getLatestMaintenanceScan.mockRejectedValue(
      new Error('scan unavailable'),
    )
    const store = useMaintenanceStore()

    await store.load()

    expect(store.events).toHaveLength(1)
    expect(store.loadError).toBeNull()
    expect(store.scanStatusError).toBe(true)
  })

  it('moves a pending event into confirmed records after review', async () => {
    maintenanceApi.listMaintenanceEvents.mockResolvedValue({
      items: [pendingEvent],
      counts: { ...counts, pending: 1 },
    })
    maintenanceApi.reviewMaintenanceEvent.mockResolvedValue({
      ...pendingEvent,
      status: 'confirmed',
      review: {
        outcome: 'accurate',
        comment: '现场确认',
        reviewedAt: '2026-12-04T09:00:00+08:00',
        reviewedBy: '本机用户',
      },
    } satisfies MaintenanceEvent)
    const store = useMaintenanceStore()

    await store.load()
    expect(store.pendingCount).toBe(1)
    expect(await store.submitReview(pendingEvent.id, 'accurate', '现场确认'))
      .toBe(true)

    expect(store.pendingCount).toBe(0)
    expect(store.confirmedCount).toBe(1)
    expect(store.events[0]?.status).toBe('confirmed')
  })

  it('updates a confirmed review through the Go service', async () => {
    maintenanceApi.listMaintenanceEvents.mockResolvedValue({
      items: [confirmedEvent],
      counts: { ...counts, confirmed: 1 },
    })
    const updated = {
      ...confirmedEvent,
      review: {
        ...confirmedEvent.review!,
        outcome: 'needs_revision',
        comment: '复核后补充',
        updatedAt: '2026-12-04T10:00:00+08:00',
      },
    } satisfies MaintenanceEvent
    maintenanceApi.reviewMaintenanceEvent.mockResolvedValue(updated)
    const store = useMaintenanceStore()

    await store.load()
    expect(
      await store.updateReview(confirmedEvent.id, 'needs_revision', '复核后补充'),
    ).toBe(true)

    expect(store.events[0]?.review?.outcome).toBe('needs_revision')
    expect(store.events[0]?.review?.updatedAt).toBe(
      '2026-12-04T10:00:00+08:00',
    )
  })

  it('keeps the form state addressable when review fails', async () => {
    maintenanceApi.listMaintenanceEvents.mockResolvedValue({
      items: [pendingEvent],
      counts: { ...counts, pending: 1 },
    })
    maintenanceApi.reviewMaintenanceEvent.mockRejectedValue(
      new Error('审核服务繁忙'),
    )
    const store = useMaintenanceStore()

    await store.load()
    expect(await store.submitReview(pendingEvent.id, 'accurate', ''))
      .toBe(false)
    expect(store.reviewError).toBe('审核服务繁忙')
    expect(store.events[0]?.status).toBe('pending')
  })

  it('applies SSE snapshots and new normalized events', async () => {
    let streamOptions:
      | {
          onEvent: (event: Record<string, unknown>) => void
        }
      | undefined
    maintenanceApi.streamMaintenanceEvents.mockImplementation(
      (options: { onEvent: (event: Record<string, unknown>) => void }) => {
        streamOptions = options
        return new Promise(() => undefined)
      },
    )
    maintenanceApi.listMaintenanceEvents.mockResolvedValue({
      items: [],
      counts,
    })
    const store = useMaintenanceStore()

    await store.start()
    streamOptions?.onEvent({
      type: 'snapshot',
      data: {
        revision: 1,
        scan: successfulScan,
        items: [pendingEvent],
        counts: { ...counts, pending: 1, watch: 1 },
      },
    })
    expect(store.events).toHaveLength(1)

    const newEvent = {
      ...confirmedEvent,
      id: 'new-event',
      status: 'pending' as const,
      review: undefined,
    }
    streamOptions?.onEvent({
      type: 'event.upserted',
      event: newEvent,
      counts: { ...counts, pending: 2, watch: 2 },
    })
    expect(store.events.map((event) => event.id)).toContain('new-event')
    store.stopStream()
  })

  it('loads full event detail only when an event is opened', async () => {
    const detailed = {
      ...pendingEvent,
      detectorTrend: {
        current24h: { doseRate: [], incident: [] },
        lastMonth: { doseRate: [], incident: [] },
        lastYear: { doseRate: [], incident: [] },
      },
    } satisfies MaintenanceEvent
    maintenanceApi.listMaintenanceEvents.mockResolvedValue({
      items: [{ ...pendingEvent, detectorTrend: undefined }],
      counts: { ...counts, pending: 1 },
    })
    maintenanceApi.getMaintenanceEvent.mockResolvedValue(detailed)
    const store = useMaintenanceStore()

    await store.load()
    await store.openEvent(pendingEvent.id)

    expect(maintenanceApi.getMaintenanceEvent).toHaveBeenCalledWith(
      pendingEvent.id,
    )
    expect(
      store.events.find((event) => event.id === pendingEvent.id),
    ).toMatchObject({ detectorTrend: detailed.detectorTrend })
    expect(store.detailLoading).toBe(false)
  })

  it('runs a manual scan and applies the returned running state', async () => {
    const running = {
      ...successfulScan,
      status: 'running' as const,
      finishedAt: null,
    }
    maintenanceApi.triggerMaintenanceScan.mockResolvedValue({
      started: true,
      scan: running,
    })
    const store = useMaintenanceStore()

    await store.runScan()

    expect(maintenanceApi.triggerMaintenanceScan).toHaveBeenCalledOnce()
    expect(store.scanStatus?.status).toBe('running')
  })
})
