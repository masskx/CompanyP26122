export type MaintenanceStatus = 'pending' | 'confirmed'

export type MaintenanceTab = 'pending' | 'confirmed'

export type MaintenanceScanStatus =
  | 'running'
  | 'ready'
  | 'partial'
  | 'failed'

export type EquipmentType = 'detector' | 'backup_power'

export type EquipmentFilter = 'all' | EquipmentType

export type HealthLevel = 'watch' | 'inspect' | 'insufficient_data'

export type EventSource =
  | 'monitoring_anomaly'
  | 'run_trend'
  | 'device_alarm'

export type ReviewOutcome = 'accurate' | 'needs_revision'

export interface MaintenanceFilters {
  siteId: string
  equipmentType: EquipmentFilter
  keyword: string
}

export interface MaintenanceWindow {
  start: string
  end: string
}

export interface MaintenanceScan {
  batchId: string
  status: MaintenanceScanStatus
  startedAt: string
  finishedAt: string | null
  error: string | null
  isStale: boolean
  window?: MaintenanceWindow
  eventCount: number
}

export interface MaintenanceScanTriggerResponse {
  started: boolean
  scan: MaintenanceScan | null
}

export interface MaintenanceEventCounts {
  pending: number
  confirmed: number
  watch: number
  inspect: number
  insufficient_data: number
}

export interface MaintenanceEventListResponse {
  items: MaintenanceEvent[]
  counts: MaintenanceEventCounts
}

export interface MaintenanceSnapshot extends MaintenanceEventListResponse {
  revision: number
  scan: MaintenanceScan | null
}

export interface TimeSeriesPoint {
  time: string
  value: number | null
}

export type DetectorTrendPeriod = 'current24h' | 'lastMonth' | 'lastYear'

export interface DetectorPeriodTrend {
  doseRate: TimeSeriesPoint[]
  incident: TimeSeriesPoint[]
}

export interface DetectorTrend {
  current24h: DetectorPeriodTrend
  lastMonth: DetectorPeriodTrend
  lastYear: DetectorPeriodTrend
}

export interface VoltageStats {
  start: string
  end: string
  mean: number | null
  min: number | null
  max: number | null
  first: number | null
  last: number | null
  change: number | null
  perHour: number | null
  points: TimeSeriesPoint[]
}

export interface BackupTrend {
  current: VoltageStats
  lastMonth: VoltageStats
  lastYear: VoltageStats
}

export interface AiFinding {
  ruleId: string
  code: string
  severity: HealthLevel | string
  metric: string
  observed: number | null
  baseline: number | null
  changePercent: number | null
  window: string
  message: string
  sourceRefs: string[]
}

export interface AiAction {
  actionCode: string
  priority: 'primary' | 'secondary'
  text: string
  requiresHumanConfirmation: boolean
}

export interface AiLimitation {
  code: string
  text: string
  affects: string
}

export interface AiAnalysis {
  summary: string
  explanation: string
  explanationSource: 'model' | 'template' | string
  findings: AiFinding[]
  actions: AiAction[]
  limitations: AiLimitation[]
}

export interface HumanReview {
  outcome: ReviewOutcome
  comment: string
  reviewedAt: string
  reviewedBy: string
  updatedAt?: string
}

interface MaintenanceEventBase {
  id: string
  batchId: string
  eventCode: string
  triggeredAt: string
  endedAt: string
  durationSeconds: number
  siteId: string
  siteName: string
  equipmentId: string
  equipmentName: string
  eventTitle: string
  eventSource: EventSource
  riskType: EquipmentType
  healthLevel: HealthLevel
  status: MaintenanceStatus
  openAtStart: boolean
  openAtEnd: boolean
  aiAnalysis: AiAnalysis
  review?: HumanReview
}

export interface DetectorMaintenanceEvent extends MaintenanceEventBase {
  equipmentType: 'detector'
  detectorTrend?: DetectorTrend
  backupTrend?: never
}

export interface BackupMaintenanceEvent extends MaintenanceEventBase {
  equipmentType: 'backup_power'
  backupTrend?: BackupTrend
  detectorTrend?: never
}

export type MaintenanceEvent =
  | DetectorMaintenanceEvent
  | BackupMaintenanceEvent

export const equipmentTypeLabels: Record<EquipmentType, string> = {
  detector: '探测器',
  backup_power: '备电',
}

export const healthLevelLabels: Record<HealthLevel, string> = {
  watch: '需关注',
  inspect: '建议检修',
  insufficient_data: '数据不足',
}

export const eventSourceLabels: Record<EventSource, string> = {
  monitoring_anomaly: '监测异常事件',
  run_trend: '运行趋势事件',
  device_alarm: '设备报警',
}

export const reviewOutcomeLabels: Record<ReviewOutcome, string> = {
  accurate: '准确',
  needs_revision: '需修正',
}

export const emptyMaintenanceCounts = (): MaintenanceEventCounts => ({
  pending: 0,
  confirmed: 0,
  watch: 0,
  inspect: 0,
  insufficient_data: 0,
})
