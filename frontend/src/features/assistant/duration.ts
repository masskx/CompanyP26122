import type { AssistantMessage } from './types'

const MAX_HISTORY_DURATION_MS = 24 * 60 * 60 * 1000

export function formatWorkDuration(
  seconds: number | null | undefined,
): string | null {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) {
    return null
  }

  const total = Math.max(0, Math.round(seconds))
  const minutes = Math.floor(total / 60)
  const remainder = total % 60
  return minutes > 0 ? `${minutes}分钟 ${remainder}秒` : `${remainder}秒`
}

export function assistantWorkDuration(
  messages: AssistantMessage[],
  message: AssistantMessage,
): number | null {
  if (message.elapsedSeconds !== undefined) {
    return message.elapsedSeconds
  }

  const index = messages.findIndex((item) => item.id === message.id)
  if (index < 0) {
    return null
  }

  let question: AssistantMessage | undefined
  for (let cursor = index - 1; cursor >= 0; cursor -= 1) {
    if (messages[cursor].role === 'user') {
      question = messages[cursor]
      break
    }
  }
  if (!question) {
    return null
  }

  const startedAt = new Date(question.createdAt).getTime()
  const finishedAt = new Date(message.createdAt).getTime()
  if (
    !Number.isFinite(startedAt) ||
    !Number.isFinite(finishedAt) ||
    finishedAt < startedAt
  ) {
    return null
  }

  const duration = finishedAt - startedAt
  return duration <= MAX_HISTORY_DURATION_MS ? duration / 1000 : null
}
