import { createApp, nextTick, type App } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../src/api'
import MaintenanceView from '../src/features/maintenance/MaintenanceView.vue'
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

beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  maintenanceApi.listMaintenanceEvents.mockResolvedValue({
    items: [],
    counts: {
      pending: 0,
      confirmed: 0,
      watch: 0,
      inspect: 0,
      insufficient_data: 0,
    },
  })
})

async function renderView(): Promise<{ app: App; cleanup: () => void }> {
  const host = document.createElement('div')
  document.body.appendChild(host)
  const app = createApp(MaintenanceView)
  app.use(createPinia())
  app.mount(host)
  await nextTick()
  await Promise.resolve()
  await nextTick()
  return {
    app,
    cleanup() {
      app.unmount()
      host.remove()
    },
  }
}

describe('maintenance view scan status', () => {
  it('shows a successful Go scan without exposing normal events', async () => {
    maintenanceApi.getLatestMaintenanceScan.mockResolvedValue({
      batchId: 'batch-scan',
      status: 'ready',
      startedAt: '2026-12-04T00:10:00+08:00',
      finishedAt: '2026-12-04T00:11:00+08:00',
      error: null,
      isStale: false,
      eventCount: 0,
    })
    const view = await renderView()

    try {
      await vi.waitFor(() => {
        expect(document.body.textContent).toContain('扫描正常')
      })
      expect(document.body.textContent).toContain('暂无待确认事件')
    } finally {
      view.cleanup()
    }
  })

  it('shows the failure reason from the Go scan record', async () => {
    maintenanceApi.getLatestMaintenanceScan.mockResolvedValue({
      batchId: 'batch-scan',
      status: 'failed',
      startedAt: '2026-12-04T00:10:00+08:00',
      finishedAt: '2026-12-04T00:11:00+08:00',
      error: '分析服务暂时不可用',
      isStale: false,
      eventCount: 0,
    })
    const view = await renderView()

    try {
      await vi.waitFor(() => {
        expect(document.body.textContent).toContain('扫描失败')
        expect(document.body.textContent).toContain('分析服务暂时不可用')
      })
    } finally {
      view.cleanup()
    }
  })

  it('keeps historical pending events when the latest batch is empty', async () => {
    const event = createMaintenanceEventFixtures().find(
      (item) => item.status === 'pending',
    )!
    maintenanceApi.listMaintenanceEvents.mockResolvedValue({
      items: [event],
      counts: {
        pending: 1,
        confirmed: 0,
        watch: 1,
        inspect: 0,
        insufficient_data: 0,
      },
    })
    maintenanceApi.getLatestMaintenanceScan.mockResolvedValue({
      batchId: 'batch-empty',
      status: 'ready',
      startedAt: '2026-12-07T00:10:00+08:00',
      finishedAt: '2026-12-07T00:11:00+08:00',
      error: null,
      isStale: false,
      eventCount: 0,
    })
    const view = await renderView()

    try {
      await vi.waitFor(() => {
        expect(document.body.textContent).toContain(
          '本批次无新事件 · 保留 1 条历史待处理',
        )
        expect(document.body.textContent).toContain(event.eventTitle)
        expect(document.body.textContent).toContain('序号')
        expect(document.body.textContent).toContain('发生时间')
        expect(document.body.textContent).toContain(event.id)
        expect(document.body.textContent).toContain('持续 10 分钟')
      })
      const row = document.querySelector('tbody tr')
      expect(row?.querySelector('.index-cell')?.textContent?.trim()).toBe('1')
      expect(row?.querySelector('.time-cell')?.textContent).toContain(
        '2026-10-15 09:42',
      )
      expect(document.body.textContent).not.toContain('MNT-')
    } finally {
      view.cleanup()
    }
  })

  it('shows event loading failure next to scan status', async () => {
    maintenanceApi.listMaintenanceEvents.mockRejectedValue(
      new Error('Request failed with status code 502'),
    )
    maintenanceApi.getLatestMaintenanceScan.mockResolvedValue({
      batchId: 'batch-scan',
      status: 'ready',
      startedAt: '2026-12-04T00:10:00+08:00',
      finishedAt: '2026-12-04T00:11:00+08:00',
      error: null,
      isStale: false,
      eventCount: 0,
    })
    const view = await renderView()

    try {
      await vi.waitFor(() => {
        expect(document.body.textContent).toContain('事件加载失败')
        expect(document.body.textContent).toContain('扫描正常')
        expect(document.body.textContent).toContain(
          'Request failed with status code 502',
        )
      })
      const retry = Array.from(document.querySelectorAll('button')).find(
        (button) => button.textContent?.trim() === '重试',
      )
      retry?.click()
      await vi.waitFor(() => {
        expect(maintenanceApi.listMaintenanceEvents).toHaveBeenCalledTimes(2)
      })
    } finally {
      view.cleanup()
    }
  })

  it('starts an immediate analysis from the scan status card', async () => {
    maintenanceApi.getLatestMaintenanceScan.mockResolvedValue({
      batchId: 'batch-scan',
      status: 'ready',
      startedAt: '2026-12-04T00:10:00+08:00',
      finishedAt: '2026-12-04T00:11:00+08:00',
      error: null,
      isStale: false,
      eventCount: 0,
    })
    maintenanceApi.triggerMaintenanceScan.mockResolvedValue({
      started: true,
      scan: {
        batchId: 'batch-scan',
        status: 'running',
        startedAt: '2026-12-04T00:10:00+08:00',
        finishedAt: null,
        error: null,
        isStale: false,
        eventCount: 0,
      },
    })
    const view = await renderView()

    try {
      await vi.waitFor(() => {
        expect(document.body.textContent).toContain('扫描正常')
      })
      const button = Array.from(document.querySelectorAll('button')).find(
        (item) => item.textContent?.trim() === '立即分析',
      )
      button?.click()
      await vi.waitFor(() => {
        expect(maintenanceApi.triggerMaintenanceScan).toHaveBeenCalledOnce()
      })
    } finally {
      view.cleanup()
    }
  })

  it('shows only one unavailable card when the backend is stopped', async () => {
    const unavailable = new ApiError('Request failed with status code 502', {
      status: 502,
    })
    maintenanceApi.listMaintenanceEvents.mockRejectedValue(unavailable)
    maintenanceApi.getLatestMaintenanceScan.mockRejectedValue(unavailable)
    const view = await renderView()

    try {
      await vi.waitFor(() => {
        expect(document.body.textContent).toContain('后端服务未启动')
      })
      expect(document.querySelectorAll('.maintenance-scan-status')).toHaveLength(0)
      expect(document.querySelectorAll('.maintenance-load-error')).toHaveLength(1)
      expect(document.body.textContent).not.toContain('重试')
    } finally {
      view.cleanup()
    }
  })
})
