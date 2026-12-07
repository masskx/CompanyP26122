import { renderMarkdown } from './markdown'

export interface ClipboardPayload {
  html?: string
  plain: string
}

export function buildClipboardPayload(
  content: string,
  richText: boolean,
): ClipboardPayload {
  return {
    plain: content,
    ...(richText ? { html: renderMarkdown(content) } : {}),
  }
}

function legacyCopy(plain: string): boolean {
  const textarea = document.createElement('textarea')
  textarea.value = plain
  textarea.setAttribute('readonly', '')
  textarea.setAttribute('aria-hidden', 'true')
  Object.assign(textarea.style, {
    position: 'fixed',
    left: '-9999px',
    top: '0',
    opacity: '0',
  })
  document.body.appendChild(textarea)
  textarea.select()
  textarea.setSelectionRange(0, textarea.value.length)
  const copied = document.execCommand('copy')
  textarea.remove()
  return copied
}

export async function copyMessageContent(
  content: string,
  richText = false,
): Promise<boolean> {
  if (!content.trim()) {
    return false
  }

  const payload = buildClipboardPayload(content, richText)
  const clipboard =
    typeof navigator === 'undefined' ? undefined : navigator.clipboard

  if (payload.html && clipboard?.write && typeof ClipboardItem !== 'undefined') {
    try {
      await clipboard.write([
        new ClipboardItem({
          'text/plain': new Blob([payload.plain], { type: 'text/plain' }),
          'text/html': new Blob([payload.html], { type: 'text/html' }),
        }),
      ])
      return true
    } catch {
      // Fall back to plain text when rich clipboard writes are unavailable.
    }
  }

  if (clipboard?.writeText) {
    try {
      await clipboard.writeText(payload.plain)
      return true
    } catch {
      // Fall back to the selection-based method below.
    }
  }

  try {
    return legacyCopy(payload.plain)
  } catch {
    return false
  }
}
