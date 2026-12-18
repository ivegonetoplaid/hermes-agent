import { afterEach, describe, expect, it, vi } from 'vitest'

import { toChatMessages } from '@/lib/chat-messages'

import { automationPromptRows } from './automation-prompt'

// pr167431-shown-reply-stays: the hand-off card row drawn from a helper turn's message.start.

const CARD = 'Background Process Finished: render'
const NOTICE = '[IMPORTANT: Background process proc_1 completed normally]'
const answered = toChatMessages([
  { id: 1, role: 'user', content: 'Render it.', timestamp: 1 },
  { id: 2, role: 'assistant', content: 'Done.', timestamp: 2 }
])

const start = (extra: Record<string, unknown> = {}) => ({ display_kind: 'process_complete', display_text: CARD, ...extra })

afterEach(() => {
  vi.useRealTimers()
})

describe('automationPromptRows', () => {
  // The row must be the one the stored notice will hydrate to, so a transcript read matches it.
  const stored = (content: string, metadata: Record<string, unknown> = {}, id = 'user-inflight-automation-t-0') =>
    toChatMessages([
      {
        role: 'user',
        content,
        display_kind: 'process_complete',
        display_metadata: { display_text: CARD, ...metadata },
        timestamp: 1_700_000_000.5
      }
    ]).map(message => ({ ...message, id }))

  it('draws the stored notice row: the notice text under the card, stamped in seconds', () => {
    vi.useFakeTimers({ now: 1_700_000_000_500 })

    expect(automationPromptRows(answered, start({ text: NOTICE }), 'turn-2')).toEqual(
      stored(NOTICE, {}, 'user-inflight-automation-turn-2-0')
    )
  })

  it('falls back to the card text when the notice text is missing or blank', () => {
    vi.useFakeTimers({ now: 1_700_000_000_500 })

    for (const text of [undefined, '   ', 42]) {
      expect(automationPromptRows(answered, start({ text }), 't')).toEqual(stored(CARD))
    }
  })

  it('keeps a diagnostic category and drops any other', () => {
    vi.useFakeTimers({ now: 1_700_000_000_500 })

    expect(automationPromptRows(answered, start({ notification_category: 'diagnostic' }), 't')).toEqual(
      stored(CARD, { notification_category: 'diagnostic' })
    )
    expect(automationPromptRows(answered, start({ notification_category: 'other' }), 't')).toEqual(stored(CARD))
  })

  it('names the row by time when the turn has no id', () => {
    vi.useFakeTimers({ now: 1234 })

    expect(automationPromptRows(answered, start(), '')[0].id).toBe('user-inflight-automation-1234-0')
  })

  it('draws nothing without a card, a kind, or when the newest visible row is already a prompt', () => {
    const prompt = toChatMessages([{ id: 3, role: 'user', content: 'Queued.', timestamp: 3 }])
    const hidden = toChatMessages([{ id: 4, role: 'assistant', content: 'note', timestamp: 4 }]).map(message => ({ ...message, hidden: true }))

    expect(automationPromptRows(answered, undefined, 't')).toEqual([])
    expect(automationPromptRows(answered, { display_text: CARD }, 't')).toEqual([])
    expect(automationPromptRows(answered, { display_kind: 7, display_text: CARD }, 't')).toEqual([])
    expect(automationPromptRows(answered, { display_kind: 'process_complete' }, 't')).toEqual([])
    expect(automationPromptRows(answered, start({ display_text: 7 }), 't')).toEqual([])
    expect(automationPromptRows(answered, start({ display_text: '  ' }), 't')).toEqual([])
    expect(automationPromptRows([...answered, ...prompt], start(), 't')).toEqual([])
    expect(automationPromptRows([...answered, ...prompt, ...hidden], start(), 't')).toEqual([])
    expect(automationPromptRows([], start(), 't')).toHaveLength(1)
  })
})
