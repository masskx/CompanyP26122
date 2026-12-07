export interface ScrollMetrics {
  clientHeight: number
  scrollHeight: number
  scrollTop: number
}

export interface QuestionPosition {
  id: string
  top: number
}

export const FOLLOW_LATEST_THRESHOLD = 56
export const SCROLL_TO_LATEST_BUTTON_THRESHOLD = 120

export function distanceFromBottom(metrics: ScrollMetrics): number {
  return Math.max(
    0,
    metrics.scrollHeight - metrics.scrollTop - metrics.clientHeight,
  )
}

export function isNearBottom(
  metrics: ScrollMetrics,
  threshold = FOLLOW_LATEST_THRESHOLD,
): boolean {
  return distanceFromBottom(metrics) <= threshold
}

export function activeQuestionAt(
  positions: QuestionPosition[],
  anchor: number,
): string | null {
  let active = positions[0]?.id ?? null
  for (const position of positions) {
    if (position.top > anchor) {
      break
    }
    active = position.id
  }
  return active
}
