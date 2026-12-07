import { describe, expect, it, vi } from 'vitest'
import {
  AssistantApiError,
  parseAssistantEvent,
  streamAssistantChat,
  type AssistantStreamEvent,
} from '../src/api/modules/assistant'
import { SSEParser } from '../src/api/sse'
import {
  buildClipboardPayload,
  copyMessageContent,
} from '../src/features/assistant/clipboard'
import {
  assistantWorkDuration,
  formatWorkDuration,
} from '../src/features/assistant/duration'
import { renderMarkdown } from '../src/features/assistant/markdown'
import {
  activeQuestionAt,
  distanceFromBottom,
  isNearBottom,
} from '../src/features/assistant/scroll'

describe('SSEParser', () => {
  it('handles events split across arbitrary CRLF chunks', () => {
    const parser = new SSEParser()

    expect(parser.push('event: session\r')).toEqual([])
    expect(parser.push('\ndata: {"session_id":"s_1"}\r')).toEqual([])
    expect(parser.push('\n\r\n')).toEqual([
      { event: 'session', data: '{"session_id":"s_1"}', id: undefined },
    ])
  })

  it('joins multiline data and ignores comments', () => {
    const parser = new SSEParser()
    const events = parser.push(
      ': heartbeat\nevent: citation\ndata: first\ndata: second\n\n',
    )

    expect(events).toHaveLength(1)
    expect(events[0]).toMatchObject({
      event: 'citation',
      data: 'first\nsecond',
    })
  })

  it('dispatches a buffered event at end of stream', () => {
    const parser = new SSEParser()
    parser.push('event: delta\ndata: {"text":"tail"}')

    expect(parser.finish()).toEqual([
      { event: 'delta', data: '{"text":"tail"}' },
    ])
  })

  it('supports CR-only line endings and strips a BOM', () => {
    const parser = new SSEParser()
    const events = parser.push(
      '\uFEFFevent: delta\rdata: {"text":"ok"}\r\r',
    )

    expect(events).toEqual([
      { event: 'delta', data: '{"text":"ok"}' },
    ])
  })
})

describe('parseAssistantEvent', () => {
  it('preserves whitespace in streamed answer text', () => {
    const event = parseAssistantEvent({
      event: 'delta',
      data: '{"text":"  第一段\\n"}',
    })

    expect(event).toEqual({ type: 'delta', text: '  第一段\n' })
  })

  it('normalizes backend citations for the UI', () => {
    const event = parseAssistantEvent(
      {
        event: 'citation',
        data: JSON.stringify({
          ref: 2,
          kind: 'data',
          title: '设备状态',
          device_id: 'AS01-ISO-RM-02',
          time_range: '最近 6 小时',
          snippet: '连续越限',
        }),
      },
      4,
    )

    expect(event).toEqual({
      type: 'citation',
      citation: {
        id: 'citation-2',
        title: '设备状态',
        source: '设备数据',
        section: 'AS01-ISO-RM-02',
        version: '',
        excerpt: '连续越限',
      },
    })
  })

  it('keeps the stored user message id from the session event', () => {
    const event = parseAssistantEvent({
      event: 'session',
      data: '{"session_id":"s_1","user_message_id":"m_user"}',
    })

    expect(event).toEqual({
      type: 'session',
      sessionId: 's_1',
      userMessageId: 'm_user',
    })
  })

  it('throws a typed error for malformed events and error events', () => {
    expect(() =>
      parseAssistantEvent({ event: 'delta', data: '{' }),
    ).toThrow(AssistantApiError)

    expect(() =>
      parseAssistantEvent({
        event: 'error',
        data: '{"code":"agent_failed","message":"model failed"}',
      }),
    ).toThrowError('model failed')
  })
})

describe('streamAssistantChat', () => {
  it('posts the message and remote session, then emits typed events', async () => {
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      expect(new Headers(init?.headers).get('X-Request-ID')).toBe('turn-test')
      expect(new Headers(init?.headers).get('X-User-Id')).toBeNull()
      expect(new Headers(init?.headers).get('X-Client-Id')).toBeNull()
      expect(JSON.parse(String(init?.body))).toEqual({
        message: '继续回答',
        session_id: 's_existing',
      })
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          const encoder = new TextEncoder()
          controller.enqueue(
            encoder.encode('event: session\ndata: {"session_id":"s_existing"}\n\n'),
          )
          controller.enqueue(
            encoder.encode('event: delta\ndata: {"text":"真实"}\n\n'),
          )
          controller.enqueue(
            encoder.encode(
              'event: done\ndata: {"message":{"content":"真实回答","session_id":"s_existing","citations":[]}}\n\n',
            ),
          )
          controller.close()
        },
      })
      return new Response(body, {
        status: 200,
        headers: { 'Content-Type': 'text/event-stream' },
      })
    })
    vi.stubGlobal('fetch', fetchMock)

    const events: AssistantStreamEvent[] = []
    await streamAssistantChat('继续回答', 's_existing', {
      requestId: 'turn-test',
      onEvent: (event) => events.push(event),
    })

    expect(fetchMock).toHaveBeenCalledOnce()
    expect(events.map((event) => event.type)).toEqual([
      'session',
      'delta',
      'done',
    ])
    expect(events[2]).toMatchObject({
      type: 'done',
      message: { content: '真实回答', sessionId: 's_existing' },
    })
    vi.unstubAllGlobals()
  })

  it('maps HTTP errors to AssistantApiError', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(
          JSON.stringify({
            code: 'assistant_upstream_timeout',
            message: 'assistant response timed out',
            request_id: 'r_1',
          }),
          {
            status: 504,
            headers: { 'Content-Type': 'application/json' },
          },
        ),
      ),
    )

    await expect(
      streamAssistantChat('你好', undefined, { onEvent: () => undefined }),
    ).rejects.toMatchObject({
      code: 'assistant_upstream_timeout',
      status: 504,
      requestId: 'r_1',
    })
    vi.unstubAllGlobals()
  })
})

describe('renderMarkdown', () => {
  it('renders supported Markdown and safe external links', () => {
    const html = renderMarkdown(
      '## 结论\n\n- 第一项\n- 第二项\n\n[资料](https://example.com/doc)',
    )

    expect(html).toContain('<h2>结论</h2>')
    expect(html).toContain('<ul>')
    expect(html).toContain('href="https://example.com/doc"')
    expect(html).toContain('target="_blank"')
    expect(html).toContain('rel="noopener noreferrer"')
  })

  it('removes scripts, styles, iframes, and images', () => {
    const html = renderMarkdown(
      '<script>alert(1)</script><style>body{display:none}</style><iframe src="x"></iframe><img src=x onerror=alert(2)>正文',
    )

    expect(html).toContain('正文')
    expect(html).not.toContain('<script')
    expect(html).not.toContain('<style')
    expect(html).not.toContain('<iframe')
    expect(html).not.toContain('<img')
    expect(html).not.toContain('onerror')
  })

  it('wraps GFM tables in a keyboard-scrollable region', () => {
    const html = renderMarkdown(
      '| 站点 | 数值 |\n| :--- | ---: |\n| AS01 | 0.123 |',
    )

    expect(html).toContain('class="assistant-table-scroll"')
    expect(html).toContain('role="region"')
    expect(html).toContain('aria-label="数据表格，可横向滚动"')
    expect(html).toContain('<table>')
    expect(html).toContain('<th align="left">站点</th>')
    expect(html).toContain('<td align="right">0.123</td>')
  })
})

describe('assistant scroll helpers', () => {
  it('measures the remaining scroll distance without negatives', () => {
    expect(
      distanceFromBottom({
        clientHeight: 400,
        scrollHeight: 1000,
        scrollTop: 200,
      }),
    ).toBe(400)
    expect(
      distanceFromBottom({
        clientHeight: 400,
        scrollHeight: 1000,
        scrollTop: 700,
      }),
    ).toBe(0)
  })

  it('only follows streaming output near the bottom', () => {
    expect(
      isNearBottom({
        clientHeight: 400,
        scrollHeight: 1000,
        scrollTop: 560,
      }),
    ).toBe(true)
    expect(
      isNearBottom({
        clientHeight: 400,
        scrollHeight: 1000,
        scrollTop: 420,
      }),
    ).toBe(false)
  })

  it('selects the latest user question above the viewport anchor', () => {
    const positions = [
      { id: 'q1', top: 80 },
      { id: 'q2', top: 240 },
      { id: 'q3', top: 460 },
    ]

    expect(activeQuestionAt(positions, 120)).toBe('q1')
    expect(activeQuestionAt(positions, 300)).toBe('q2')
    expect(activeQuestionAt(positions, 600)).toBe('q3')
  })
})

describe('clipboard payload', () => {
  it('keeps Markdown as plain text and adds safe rich text', () => {
    const payload = buildClipboardPayload(
      '| 站点 | 数值 |\n| --- | --- |\n| AS01 | 0.123 |',
      true,
    )

    expect(payload.plain).toContain('| AS01 | 0.123 |')
    expect(payload.html).toContain('<table>')
    expect(payload.html).toContain('assistant-table-scroll')
  })

  it('writes plain fallback text and rejects empty content', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { clipboard: { writeText } })

    try {
      await expect(copyMessageContent('复制内容')).resolves.toBe(true)
      expect(writeText).toHaveBeenCalledWith('复制内容')
      await expect(copyMessageContent('   ')).resolves.toBe(false)
    } finally {
      vi.unstubAllGlobals()
    }
  })
})

describe('assistant work duration', () => {
  it('formats the recorded elapsed time', () => {
    expect(formatWorkDuration(140)).toBe('2分钟 20秒')
    expect(formatWorkDuration(9.4)).toBe('9秒')
    expect(formatWorkDuration(null)).toBeNull()
  })

  it('falls back to persisted question and answer timestamps', () => {
    const messages = [
      {
        id: 'u1',
        role: 'user' as const,
        content: '问题',
        createdAt: '2026-12-04T08:00:00Z',
      },
      {
        id: 'a1',
        role: 'assistant' as const,
        content: '回答',
        createdAt: '2026-12-04T08:02:20Z',
      },
    ]

    expect(assistantWorkDuration(messages, messages[1])).toBe(140)
  })

  it('prefers elapsedSeconds when streaming recorded it', () => {
    const message = {
      id: 'a1',
      role: 'assistant' as const,
      content: '回答',
      createdAt: '2026-12-04T08:02:20Z',
      elapsedSeconds: 12.4,
    }

    expect(assistantWorkDuration([message], message)).toBe(12.4)
  })
})
