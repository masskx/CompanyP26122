import type {
  AiAnalysis,
  BackupTrend,
  DetectorPeriodTrend,
  DetectorTrend,
  MaintenanceEvent,
  VoltageStats,
} from '../../src/features/maintenance/types'

function analysis(
  explanation: string,
  summary = explanation,
): AiAnalysis {
  return {
    summary,
    explanation,
    explanationSource: 'model',
    findings: [
      {
        ruleId: 'DETECTOR-DEVICE-OFFLINE',
        code: 'detector.offline',
        severity: 'inspect',
        metric: 'status',
        observed: 4,
        baseline: null,
        changePercent: null,
        window: '2026-10-15T09:42:00+08:00/2026-10-15T09:52:00+08:00',
        message: summary,
        sourceRefs: [],
      },
    ],
    actions: [
      {
        actionCode: 'detector.onsite_inspection',
        priority: 'primary',
        text: '安排现场核查并确认通信状态',
        requiresHumanConfirmation: true,
      },
    ],
    limitations: [],
  }
}

function detectorPeriod(
  doseRate: Array<number | null>,
): DetectorPeriodTrend {
  const times = ['00:00', '08:00', '16:00', '24:00']
  return {
    doseRate: times.map((time, index) => ({
      time,
      value: doseRate[index] ?? null,
    })),
    incident: [{ time: '16:00', value: doseRate[2] ?? null }],
  }
}

function detectorTrend(multiplier = 1): DetectorTrend {
  const period = (scale: number) =>
    detectorPeriod(
      [0.052, 0.078, 0.061, null].map((value) =>
        value === null ? null : Number((value * scale).toFixed(3)),
      ),
    )

  return {
    current24h: period(multiplier),
    lastMonth: period(multiplier * 0.93),
    lastYear: period(multiplier * 0.88),
  }
}

function voltageStats(
  values: number[],
  start: string,
  end: string,
): VoltageStats {
  const times = ['00:00', '06:00', '12:00', '18:00']
  const first = values[0] ?? null
  const last = values.at(-1) ?? null
  return {
    start,
    end,
    mean: values.reduce((sum, value) => sum + value, 0) / values.length,
    min: Math.min(...values),
    max: Math.max(...values),
    first,
    last,
    change: first === null || last === null ? null : last - first,
    perHour: -0.043,
    points: times.map((time, index) => ({
      time,
      value: values[index] ?? null,
    })),
  }
}

function backupTrend(): BackupTrend {
  return {
    current: voltageStats(
      [12.18, 12.02, 11.75, 11.42],
      '2026-10-15T00:00:00+08:00',
      '2026-10-15T20:00:00+08:00',
    ),
    lastMonth: voltageStats(
      [12.2, 12.15, 12.08, 12.01],
      '2026-09-15T00:00:00+08:00',
      '2026-09-15T20:00:00+08:00',
    ),
    lastYear: voltageStats(
      [12.21, 12.17, 12.1, 12.04],
      '2025-10-15T00:00:00+08:00',
      '2025-10-15T20:00:00+08:00',
    ),
  }
}

const common = {
  batchId: 'batch-20261015',
  triggeredAt: '2026-10-15T09:42:00+08:00',
  endedAt: '2026-10-15T09:52:00+08:00',
  durationSeconds: 600,
  openAtStart: false,
  openAtEnd: false,
}

const testEvents = [
  {
    ...common,
    id: 'AS06:AS06-DET-01:detector.status:1',
    eventCode: 'detector.status',
    siteId: 'AS06',
    siteName: '监测站 06',
    equipmentId: 'AS06-DET-01',
    equipmentName: 'AS06-DET-01 电离室探测器',
    equipmentType: 'detector',
    riskType: 'detector',
    eventTitle: '剂量率短时波动事件',
    eventSource: 'monitoring_anomaly',
    healthLevel: 'watch',
    status: 'pending',
    detectorTrend: detectorTrend(1.08),
    aiAnalysis: analysis(
      'AS06 剂量率短时升高，建议核查设备自检记录。',
    ),
  },
  {
    ...common,
    id: 'AS08:AS08-DET-01:detector.offline:1',
    eventCode: 'detector.offline',
    siteId: 'AS08',
    siteName: '监测站 08',
    equipmentId: 'AS08-DET-01',
    equipmentName: 'AS08-DET-01 电离室探测器',
    equipmentType: 'detector',
    riskType: 'detector',
    eventTitle: '探测器数据不足',
    eventSource: 'device_alarm',
    healthLevel: 'insufficient_data',
    status: 'pending',
    detectorTrend: detectorTrend(0.72),
    aiAnalysis: analysis(
      '有效剂量率数据不足，当前无法判断设备状态。',
    ),
  },
  {
    ...common,
    id: 'AS06:AS06-BAT-01:backup.mains_lost:1',
    eventCode: 'backup.mains_lost',
    siteId: 'AS06',
    siteName: '监测站 06',
    equipmentId: 'AS06-BAT-01',
    equipmentName: 'AS06-BAT-01 备电系统',
    equipmentType: 'backup_power',
    riskType: 'backup_power',
    eventTitle: '市电丢失',
    eventSource: 'run_trend',
    healthLevel: 'inspect',
    status: 'pending',
    backupTrend: backupTrend(),
    aiAnalysis: analysis(
      'AS06 备电电压持续下降，建议安排容量测试。',
    ),
  },
  {
    ...common,
    id: 'BS11:BS11-BAT-01:backup.mains_lost:1',
    eventCode: 'backup.mains_lost',
    siteId: 'BS11',
    siteName: '东钱家村',
    equipmentId: 'BS11-BAT-01',
    equipmentName: 'BS11-BAT-01 备电系统',
    equipmentType: 'backup_power',
    riskType: 'backup_power',
    eventTitle: '市电丢失',
    eventSource: 'run_trend',
    healthLevel: 'watch',
    status: 'confirmed',
    backupTrend: backupTrend(),
    aiAnalysis: analysis('备电事件已核查。'),
    review: {
      outcome: 'accurate',
      comment: '已核对充电记录。',
      reviewedAt: '2026-10-15T08:30:00+08:00',
      reviewedBy: '测试用户',
    },
  },
] satisfies MaintenanceEvent[]

export function createMaintenanceEventFixtures(): MaintenanceEvent[] {
  return structuredClone(testEvents)
}
