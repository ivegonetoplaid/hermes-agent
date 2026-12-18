// Test bed, spot pr169393-unpin-writes-durable: an unpin from any surface writes
// pinned=false to the row's own profile and connection, once, and drops every alias.
// The test bed copies this file next to session-pin-sync.ts in its scratch tree.
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'

import type { HermesConnection } from '@/global'
import type { SessionInfo } from '@/types/hermes'

const patch = vi.fn<(id: string, pinned: boolean, scope?: unknown) => Promise<{ ok: boolean }>>(() =>
  Promise.resolve({ ok: true })
)

vi.mock('@/hermes', () => ({
  setApiRequestProfile: () => {},
  setSessionPinnedRemote: (id: string, pinned: boolean, scope?: unknown) => patch(id, pinned, scope)
}))

import { $pinnedSessionIds } from '@/store/layout'
import { $sessions, setConnection } from '@/store/session'

import { localPinToggleCount, resetSessionPinMirror, unpinSessionSynced, watchSessionPins } from './session-pin-sync'

const row = (id: string, extra: Partial<SessionInfo> = {}): SessionInfo =>
  ({ id, message_count: 1, source: 'cli', started_at: 0, title: id, ...extra }) as SessionInfo

const remote = (connectionId: string): HermesConnection =>
  ({
    baseUrl: 'https://gw.example:8443',
    connectionId,
    mode: 'remote',
    profile: 'default',
    token: 't',
    wsUrl: 'ws://x'
  }) as unknown as HermesConnection

const flush = async () => {
  for (let i = 0; i < 5; i++) {
    await Promise.resolve()
  }
}

const unpinWrites = () => patch.mock.calls.filter(([, pinned]) => pinned === false)

beforeAll(() => {
  ;(globalThis as { window?: unknown }).window ??= {}
  ;(window as unknown as { hermesDesktop: unknown }).hermesDesktop = {}
  watchSessionPins()
})

beforeEach(async () => {
  setConnection(null)
  $sessions.set([])
  $pinnedSessionIds.set([])
  resetSessionPinMirror()
  await flush()
  patch.mockReset()
  patch.mockImplementation(() => Promise.resolve({ ok: true }))
})

describe('unpinSessionSynced writes the durable flag where the row lives', () => {
  it('writes once, to the row profile, leaving a same-id twin in another profile alone', async () => {
    const work = row('twin', { pinned: true, profile: 'work' })
    $sessions.set([work, row('other', { pinned: true, profile: 'home' })])
    $pinnedSessionIds.set(['twin', 'other'])
    await flush()
    patch.mockClear()

    unpinSessionSynced('twin', work)
    await flush()

    expect(unpinWrites()).toEqual([['twin', false, 'work']])
    expect(patch.mock.calls.filter(([, pinned]) => pinned === true)).toEqual([])
    expect($pinnedSessionIds.get()).toEqual(['other'])
  })

  it('names the row connection and profile, not the active one', async () => {
    setConnection(remote('conn-active'))
    await flush()
    const elsewhere = row('far', { connection_id: 'conn-far', pinned: true, profile: 'work' } as Partial<SessionInfo>)
    $sessions.set([elsewhere])
    await flush()
    patch.mockClear()

    unpinSessionSynced('far', elsewhere)
    await flush()

    expect(unpinWrites()).toEqual([['far', false, { connectionId: 'conn-far', profile: 'work' }]])
  })

  it('finds the loaded row when no row is passed, and still writes for an id with no row', async () => {
    $sessions.set([row('loaded', { pinned: true, profile: 'work' })])
    $pinnedSessionIds.set(['loaded', 'orphan', 'keep'])
    await flush()
    patch.mockClear()

    unpinSessionSynced('orphan')
    await flush()
    expect($pinnedSessionIds.get()).toEqual(['loaded', 'keep'])

    unpinSessionSynced('loaded')
    await flush()

    expect(unpinWrites()).toEqual([
      ['orphan', false, undefined],
      ['loaded', false, 'work']
    ])
    expect($pinnedSessionIds.get()).toEqual(['keep'])
  })

  it('drops every alias of a lineage held under any identity, and keeps unrelated pins', async () => {
    const tip = row('tip2', { _lineage_ids: ['root2', 'mid2'], _lineage_root_id: 'root2', pinned: true })
    $sessions.set([tip])
    $pinnedSessionIds.set(['keep', 'root2', 'mid2', 'tip2'])
    await flush()
    patch.mockClear()
    const ids = ['root2', 'mid2', 'tip2', 'keep']
    const before = ids.map(localPinToggleCount)

    unpinSessionSynced('tip2', tip)
    await flush()

    expect($pinnedSessionIds.get()).toEqual(['keep'])
    // Each dropped alias counts as one local toggle, so an older in-flight write is ignored.
    expect(ids.map((id, i) => localPinToggleCount(id) - before[i])).toEqual([1, 1, 1, 0])
    expect(unpinWrites()).toEqual([['root2', false, undefined]])
  })

  it('survives a rejected write: the pin stays dropped locally', async () => {
    const flagged = row('rej', { pinned: true })
    $sessions.set([flagged])
    $pinnedSessionIds.set(['rej'])
    await flush()
    patch.mockClear()
    patch.mockImplementationOnce(() => Promise.reject(new Error('offline')))

    unpinSessionSynced('rej', flagged)
    await flush()

    expect(unpinWrites()).toEqual([['rej', false, undefined]])
    expect($pinnedSessionIds.get()).toEqual([])
  })
})
