import { createApp, nextTick, type App } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { describe, expect, it, vi } from 'vitest'
import MaintenanceEventDialog from '../src/features/maintenance/components/MaintenanceEventDialog.vue'
import type { MaintenanceEvent } from '../src/features/maintenance/types'
import { createMaintenanceEventFixtures } from './fixtures/maintenanceEvents'

vi.mock('../src/features/maintenance/components/EChart.vue', () => ({
  default: {
    name: 'EChart',
    props: ['option', 'label', 'height'],
    template: '<div class="echart-stub" role="img" :aria-label="label"></div>',
  },
}))

async function renderDialog(event: MaintenanceEvent) {
  setActivePinia(createPinia())
  const host = document.createElement('div')
  document.body.appendChild(host)

  const app: App = createApp(MaintenanceEventDialog, { event })
  app.mount(host)
  await nextTick()

  return {
    cleanup() {
      app.unmount()
      host.remove()
    },
  }
}

describe('maintenance event trend data', () => {
  it('uses a single health level without a separate analysis status', () => {
    const events = createMaintenanceEventFixtures()
    const healthLevels = new Set(events.map((event) => event.healthLevel))

    expect(healthLevels).toEqual(
      new Set(['watch', 'inspect', 'insufficient_data']),
    )
    expect(events.every((event) => !('analysisStatus' in event))).toBe(true)
  })

  it('keeps detector and backup trends mutually exclusive', () => {
    const events = createMaintenanceEventFixtures()

    expect(events.some((event) => event.equipmentType === 'detector')).toBe(true)
    expect(
      events.some((event) => event.equipmentType === 'backup_power'),
    ).toBe(true)

    for (const event of events) {
      if (event.equipmentType === 'detector') {
        expect(event).toHaveProperty('detectorTrend')
        expect('backupTrend' in event).toBe(false)
      } else {
        expect(event).toHaveProperty('backupTrend')
        expect('detectorTrend' in event).toBe(false)
      }
    }
  })

  it('renders the canonical event id with a copy control', async () => {
    const event = createMaintenanceEventFixtures()[0]
    expect(event).toBeDefined()
    const dialog = await renderDialog(event)

    try {
      expect(document.body.textContent).toContain('事件 ID')
      expect(document.body.textContent).toContain(event.id)
      expect(
        document.querySelector('button[aria-label="复制事件 ID"]'),
      ).not.toBeNull()
    } finally {
      dialog.cleanup()
    }
  })

  it('only renders the backup data panel for a backup event', async () => {
    const event = createMaintenanceEventFixtures().find(
      (item) =>
        item.equipmentType === 'backup_power' &&
        item.eventCode === 'backup.mains_lost' &&
        item.status === 'pending',
    )

    expect(event).toBeDefined()
    const dialog = await renderDialog(event!)

    try {
      expect(document.body.textContent).toContain('备电电压与历史参考')
      expect(document.body.textContent).toContain('历史均值保持率')
      expect(document.body.textContent).toContain('97.7%')
      expect(document.body.textContent).toContain('建议检修')
      expect(document.body.textContent).toContain('11.843 V')
      expect(document.body.textContent).toContain('区间变化')
      expect(document.querySelector('.echart-stub')).toBeNull()
      expect(document.body.textContent).not.toContain(
        '模拟数据 · 服务端返回',
      )
      expect(document.body.textContent).not.toContain(
        '电量仅反映当前荷电水平',
      )
      expect(document.body.textContent).not.toContain(
        '需结合完整充放电过程进一步核实。',
      )
      expect(document.body.textContent).not.toContain(
        '电离室 · 剂量率与异常区间',
      )
    } finally {
      dialog.cleanup()
    }
  })

  it('only renders the detector data panel for a detector event', async () => {
    const event = createMaintenanceEventFixtures().find(
      (item) =>
        item.equipmentType === 'detector' &&
        item.eventCode === 'detector.status',
    )

    expect(event).toBeDefined()
    const dialog = await renderDialog(event!)

    try {
      expect(document.body.textContent).toContain('电离室 · 剂量率与异常区间')
      expect(document.body.textContent).not.toContain(
        '近 24 小时电量与续航参考',
      )
    } finally {
      dialog.cleanup()
    }
  })

  it('renders only chart data and the AI conclusion in the analysis area', async () => {
    const event = createMaintenanceEventFixtures().find(
      (item) => item.eventCode === 'detector.status',
    )

    expect(event).toBeDefined()
    const dialog = await renderDialog(event!)

    try {
      expect(document.body.textContent).toContain('电离室 · 剂量率与异常区间')
      expect(document.body.textContent).toContain('AI 分析结论')
      expect(document.body.textContent).toContain(event!.aiAnalysis.explanation)
      expect(document.querySelector('.analysis-summary__mark')).toBeNull()
      expect(document.body.textContent).toContain('发现项')
      expect(document.body.textContent).toContain('建议动作')
      expect(document.body.textContent).not.toContain('数据限制')
    } finally {
      dialog.cleanup()
    }
  })

  it('lays out the AI conclusion and review workflow in three columns', async () => {
    const event = createMaintenanceEventFixtures().find(
      (item) => item.eventCode === 'detector.status',
    )

    expect(event).toBeDefined()
    const dialog = await renderDialog(event!)

    try {
      const workspace = document.querySelector('.result-workspace')
      expect(workspace).not.toBeNull()
      expect(workspace?.querySelectorAll(':scope > .result-column')).toHaveLength(
        3,
      )
      expect(document.body.textContent).toContain('人工审核与归档')
      expect(document.body.textContent).toContain('确认归档')
      expect(document.body.textContent).toContain('审核说明')
      expect(document.body.textContent).toContain('（选填）')
    } finally {
      dialog.cleanup()
    }
  })
})
