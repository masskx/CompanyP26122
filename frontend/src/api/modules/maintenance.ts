import http from '../client'
import { ApiError } from '../client'
import { SSEParser, type ServerSentEvent } from '../sse'
import type {
  MaintenanceEvent,
  MaintenanceEventCounts,
  MaintenanceEventListResponse,
  MaintenanceScan,
  MaintenanceScanTriggerResponse,
  MaintenanceSnapshot,
  MaintenanceStatus,
  ReviewOutcome,
} from '@/features/maintenance/types'

const eventsPath = '/v1/maintenance/events'

export function listMaintenanceEvents(
  status?: MaintenanceStatus,
): Promise<MaintenanceEventListResponse> {
  return http
    .get<MaintenanceEventListResponse>(eventsPath, {
      params: status ? { status } : undefined,
    })
    .then((response) => response.data)
}

export function getMaintenanceEvent(id: string): Promise<MaintenanceEvent> {
  return http
    .get<MaintenanceEvent>(`${eventsPath}/${encodeURIComponent(id)}`)
    .then((response) => response.data)
}

export function reviewMaintenanceEvent(
  id: string,
  outcome: ReviewOutcome,
  comment: string,
): Promise<MaintenanceEvent> {
  return http
    .put<MaintenanceEvent>(
      `${eventsPath}/${encodeURIComponent(id)}/review`,
      { outcome, comment },
    )
    .then((response) => response.data)
}

export function getLatestMaintenanceScan(): Promise<MaintenanceScan | null> {
  return http
    .get<{ scan: MaintenanceScan | null }>(
      '/v1/maintenance/scan-status/latest',
    )
    .then((response) => response.data.scan)
}

export function triggerMaintenanceScan(): Promise<MaintenanceScanTriggerResponse> {
  return http
    .post<MaintenanceScanTriggerResponse>('/v1/maintenance/scans')
    .then((response) => response.data)
}

export type MaintenanceStreamEvent =
  | { type: 'snapshot'; data: MaintenanceSnapshot }
  | {
      type: 'event.upserted'
      event: MaintenanceEvent
      counts: MaintenanceEventCounts
    }
  | { type: 'scan.updated'; scan: MaintenanceScan | null }

interface MaintenanceStreamOptions {
  signal?: AbortSignal
  onEvent: (event: MaintenanceStreamEvent) => void
}

export async function streamMaintenanceEvents(
  options: MaintenanceStreamOptions,
): Promise<void> {
  const apiBase = import.meta.env.VITE_API_BASE_URL?.trim() || '/api'
  const response = await fetch(
    `${apiBase.replace(/\/$/, '')}/v1/maintenance/events/stream`,
    {
      headers: { Accept: 'text/event-stream' },
      signal: options.signal,
    },
  )
  if (!response.ok) {
    throw new ApiError(
      `维护事件流请求失败（HTTP ${response.status}）`,
      { status: response.status },
    )
  }
  if (!response.body) {
    throw new ApiError('当前浏览器无法读取维护事件流')
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  const parser = new SSEParser()
  const consume = (events: ServerSentEvent[]) => {
    for (const raw of events) {
      const event = parseMaintenanceStreamEvent(raw)
      if (event) {
        options.onEvent(event)
      }
    }
  }

  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) {
        break
      }
      consume(parser.push(decoder.decode(value, { stream: true })))
    }
    consume(parser.push(decoder.decode()))
    consume(parser.finish())
  } finally {
    await reader.cancel().catch(() => undefined)
    reader.releaseLock()
  }
}

function parseMaintenanceStreamEvent(
  raw: ServerSentEvent,
): MaintenanceStreamEvent | null {
  let data: unknown
  try {
    data = JSON.parse(raw.data)
  } catch {
    return null
  }
  if (raw.event === 'snapshot' && isRecord(data) && Array.isArray(data.items)) {
    return { type: 'snapshot', data: data as unknown as MaintenanceSnapshot }
  }
  if (
    raw.event === 'event.upserted' &&
    isRecord(data) &&
    isRecord(data.event) &&
    isRecord(data.counts)
  ) {
    return {
      type: 'event.upserted',
      event: data.event as unknown as MaintenanceEvent,
      counts: data.counts as unknown as MaintenanceEventCounts,
    }
  }
  if (raw.event === 'scan.updated' && isRecord(data)) {
    return {
      type: 'scan.updated',
      scan: data.scan as MaintenanceScan | null,
    }
  }
  return null
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}
