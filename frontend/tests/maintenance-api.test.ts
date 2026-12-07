import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMaintenanceEventFixtures } from './fixtures/maintenanceEvents'

const clientMocks = vi.hoisted(() => ({
  get: vi.fn(),
  put: vi.fn(),
  post: vi.fn(),
}))

vi.mock('../src/api/client', () => ({ default: clientMocks }))

import {
  getLatestMaintenanceScan,
  getMaintenanceEvent,
  listMaintenanceEvents,
  reviewMaintenanceEvent,
  streamMaintenanceEvents,
  triggerMaintenanceScan,
} from '../src/api/modules/maintenance'

beforeEach(() => {
  vi.clearAllMocks()
  vi.unstubAllGlobals()
})

describe('maintenance API', () => {
  it('loads the event list and passes an optional status filter', async () => {
    const event = createMaintenanceEventFixtures()[0]
    clientMocks.get.mockResolvedValue({
      data: {
        items: [event],
        counts: {
          pending: 1,
          confirmed: 0,
          watch: 1,
          inspect: 0,
          insufficient_data: 0,
        },
      },
    })

    await expect(listMaintenanceEvents('pending')).resolves.toMatchObject({
      counts: {
        pending: 1,
        confirmed: 0,
        watch: 1,
        inspect: 0,
        insufficient_data: 0,
      },
    })
    expect(clientMocks.get).toHaveBeenCalledWith('/v1/maintenance/events', {
      params: { status: 'pending' },
    })
  })

  it('encodes event ids for detail and review requests', async () => {
    const event = createMaintenanceEventFixtures()[0]
    clientMocks.get.mockResolvedValue({ data: event })
    clientMocks.put.mockResolvedValue({
      data: { ...event, status: 'confirmed' },
    })

    await getMaintenanceEvent('mock/event')
    expect(clientMocks.get).toHaveBeenCalledWith(
      '/v1/maintenance/events/mock%2Fevent',
    )

    await reviewMaintenanceEvent('mock/event', 'accurate', '已核查')
    expect(clientMocks.put).toHaveBeenCalledWith(
      '/v1/maintenance/events/mock%2Fevent/review',
      { outcome: 'accurate', comment: '已核查' },
    )
  })

  it('extracts the latest scan record or null', async () => {
    clientMocks.get.mockResolvedValue({
      data: {
        scan: {
          batchId: 'batch-scan',
          status: 'ready',
          startedAt: '2026-12-04T00:10:00+08:00',
          finishedAt: '2026-12-04T00:11:00+08:00',
          error: null,
          isStale: false,
          eventCount: 0,
        },
      },
    })

    await expect(getLatestMaintenanceScan()).resolves.toMatchObject({
      batchId: 'batch-scan',
      status: 'ready',
    })
  })

  it('starts a manual maintenance scan', async () => {
    clientMocks.post.mockResolvedValue({
      data: {
        started: true,
        scan: {
          batchId: '',
          status: 'running',
          startedAt: '2026-12-04T00:10:00+08:00',
          finishedAt: null,
          error: null,
          isStale: false,
          eventCount: 0,
        },
      },
    })

    await expect(triggerMaintenanceScan()).resolves.toMatchObject({
      started: true,
    })
    expect(clientMocks.post).toHaveBeenCalledWith('/v1/maintenance/scans')
  })

  it('parses maintenance snapshot and incremental SSE events', async () => {
    const event = createMaintenanceEventFixtures()[0]
    const encoder = new TextEncoder()
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(
          encoder.encode(
            'id: 2\nevent: snapshot\ndata: {"revision":2,"scan":null,"items":[],"counts":{"pending":0,"confirmed":0,"watch":0,"inspect":0,"insufficient_data":0}}\n\n',
          ),
        )
        controller.enqueue(
          encoder.encode(
            `id: 3\nevent: event.upserted\ndata: ${JSON.stringify({
              event,
              counts: {
                pending: 1,
                confirmed: 0,
                watch: 1,
                inspect: 0,
                insufficient_data: 0,
              },
            })}\n\n`,
          ),
        )
        controller.close()
      },
    })
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        body,
      }),
    )
    const received: string[] = []

    await streamMaintenanceEvents({
      onEvent(event) {
        received.push(event.type)
      },
    })

    expect(received).toEqual(['snapshot', 'event.upserted'])
  })

})
