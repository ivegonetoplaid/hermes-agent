import type { GatewayEventName } from '@hermes/shared'
import { act, cleanup, render, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import { stubThreadEnvironment, stubThreadViewportSize, ThreadRuntime } from '@/components/assistant-ui/test-utils'
import { Thread } from '@/components/assistant-ui/thread'
import { type ChatMessage, toChatMessages } from '@/lib/chat-messages'
import { coalesceToolOnlyAssistants, createToolMergeCache, toRuntimeMessage } from '@/lib/chat-runtime'

import { type MessageStreamHarness, renderMessageStream } from './test-harness'

// A helper (async delegation) finishes right after a reply. Its completion wakes a new turn whose
// message.start carries the async-result card. That turn calls a tool, then answers. The first
// reply, already read on screen, must stay visible once both turns settle.

const SID = 'helper-wake-fold'
const FIRST = 'FIRST-ANSWER the report you read'
const SECOND = 'SECOND-ANSWER after the helper finished'

afterEach(cleanup)

let h: MessageStreamHarness

const send = (type: GatewayEventName, payload: Record<string, unknown> = {}) =>
  act(() => h.handleEvent({ type, payload, session_id: SID }))

async function visibleText(messages: ChatMessage[]): Promise<string> {
  stubThreadEnvironment()
  stubThreadViewportSize()
  const runtime = coalesceToolOnlyAssistants(messages, createToolMergeCache())
    .filter(m => !m.hidden)
    .map(toRuntimeMessage)
  const view = render(
    <ThreadRuntime messages={runtime}>
      <Thread />
    </ThreadRuntime>
  )
  await waitFor(() => expect(view.container.textContent).toContain(SECOND))
  const clone = view.container.cloneNode(true) as HTMLElement
  clone.querySelectorAll('[hidden], [aria-hidden="true"], .hidden, .sr-only').forEach(n => n.remove())
  return clone.textContent ?? ''
}

describe('helper completion wake', () => {
  it('keeps the reply before a delegation-woken turn visible after it settles', async () => {
    h = renderMessageStream(SID)
    h.states.set(SID, { ...h.state(), messages: toChatMessages([{ id: 1, role: 'user', content: 'Go.', timestamp: 1 }]) })

    await send('message.start', { turn_id: 'turn-1' })
    await send('tool.start', { name: 'terminal', tool_id: 'c1', args: { command: 'ls' } })
    await send('tool.complete', { name: 'terminal', tool_id: 'c1', result: 'ok' })
    await send('message.delta', { text: FIRST })
    await send('message.complete', { text: FIRST })
    await send('session.info', { running: false })

    await send('message.start', {
      turn_id: 'turn-2',
      display_kind: 'async_delegation_complete',
      display_text: '1 background agent finished',
      text: '[delegation result]'
    })
    await send('tool.start', { name: 'read_file', tool_id: 'c2', args: { path: 'x' } })
    await send('tool.complete', { name: 'read_file', tool_id: 'c2', result: 'ok' })
    await send('message.delta', { text: SECOND })
    await send('message.complete', { text: SECOND })
    await send('session.info', { running: false })

    const text = await visibleText(h.state().messages)

    expect(text).toContain(SECOND)
    expect(text).toContain(FIRST)
  })

  it('control: the same chat read back from storage (Ctrl+R) shows both replies', async () => {
    const call = (id: string, name: string) => [{ id, type: 'function', function: { name, arguments: '{}' } }]
    const stored = toChatMessages([
      { id: 1, role: 'user', content: 'Go.', timestamp: 1 },
      { id: 2, role: 'assistant', content: '', tool_calls: call('c1', 'terminal'), timestamp: 2 },
      { id: 3, role: 'tool', content: 'ok', tool_call_id: 'c1', timestamp: 3 },
      { id: 4, role: 'assistant', content: FIRST, timestamp: 4 },
      {
        id: 5,
        role: 'user',
        content: '[delegation result]',
        display_kind: 'async_delegation_complete',
        display_metadata: JSON.stringify({ display_text: '1 background agent finished' }),
        timestamp: 5
      },
      { id: 6, role: 'assistant', content: '', tool_calls: call('c2', 'read_file'), timestamp: 6 },
      { id: 7, role: 'tool', content: 'ok', tool_call_id: 'c2', timestamp: 7 },
      { id: 8, role: 'assistant', content: SECOND, timestamp: 8 }
    ] as never)

    const text = await visibleText(stored)

    expect(text).toContain(FIRST)
  })
})
