// @vitest-environment jsdom
// Test bed, spot pr167819-cached-pin-no-replay: random sequences of boots with cached
// pins, server pages (pinned true/false/absent, stale pages arriving late), user pins
// and unpins, connection rescopes and rejected PATCHes. After every step:
//   (a) no PATCH pinned=true for an id whose loaded row says pinned=false, unless the
//       user pinned it since the last boot or rescope;
//   (b) a pin the user makes, once its row loads on the same connection, reaches a
//       PATCH pinned=true (or the row already says pinned=true);
//   (c) every PATCH names the loaded row's own profile.
// The test bed copies this file next to session-pin-sync.ts in its scratch tree.
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'

import type { HermesConnection } from '@/global'
import type { SessionInfo } from '@/types/hermes'

type Scope = null | string | undefined | { connectionId?: string; profile?: null | string }

const patch = vi.fn<(id: string, pinned: boolean, scope?: Scope) => Promise<{ ok: boolean }>>(() =>
  Promise.resolve({ ok: true })
)

vi.mock('@/hermes', () => ({
  setApiRequestProfile: () => {},
  setSessionPinnedRemote: (id: string, pinned: boolean, scope?: Scope) => patch(id, pinned, scope)
}))

const PIN_KEY = 'hermes.desktop.pinnedSessions'
const IDS = ['a', 'b', 'c'] as const
const PROFILE: Record<string, string | undefined> = { a: undefined, b: 'work', c: undefined }
const GATEWAYS = ['https://gw-x.example', 'https://gw-y.example']

const row = (id: string, pinned: boolean | undefined): SessionInfo => {
  const base = { id, message_count: 1, source: 'cli', started_at: 0, title: id } as SessionInfo

  return {
    ...base,
    ...(PROFILE[id] ? { profile: PROFILE[id] } : {}),
    ...(pinned === undefined ? {} : { pinned })
  } as SessionInfo
}

const remote = (baseUrl: string): HermesConnection =>
  ({ baseUrl, mode: 'remote', profile: 'default', token: 't', wsUrl: 'ws://x' }) as unknown as HermesConnection

const flush = async () => {
  for (let i = 0; i < 5; i++) {
    await Promise.resolve()
  }
}

/** mulberry32: a seeded PRNG, so a failing sequence replays from its seed. */
function rng(seed: number) {
  let t = seed >>> 0

  return () => {
    t = (t + 0x6d2b79f5) >>> 0
    let r = Math.imul(t ^ (t >>> 15), 1 | t)
    r = (r + Math.imul(r ^ (r >>> 7), 61 | r)) ^ r

    return ((r ^ (r >>> 14)) >>> 0) / 4294967296
  }
}

const profileOf = (scope: Scope) => (scope && typeof scope === 'object' ? scope.profile : scope) ?? undefined

async function boot(cached: string[]) {
  window.localStorage.setItem(PIN_KEY, JSON.stringify(cached))
  vi.resetModules()
  const layout = await import('@/store/layout')
  const session = await import('@/store/session')
  const sync = await import('./session-pin-sync')
  sync.watchSessionPins()
  await flush()

  return { ...layout, ...session }
}

beforeAll(async () => {
  await import('./session-pin-sync')
}, 120_000)

beforeEach(() => {
  ;(globalThis as { window?: unknown }).window ??= {}
  ;(window as unknown as { hermesDesktop: unknown }).hermesDesktop = {}
  window.localStorage.clear()
  patch.mockReset()
  patch.mockImplementation(() => Promise.resolve({ ok: true }))
})

async function runSequence(seed: number): Promise<string[]> {
  const next = rng(seed)
  const pick = <T>(items: readonly T[]): T => items[Math.floor(next() * items.length)]
  const subset = () => IDS.filter(() => next() < 0.5)
  const log: string[] = []
  const problems: string[] = []

  let stores = await boot(subset())
  log.push('boot')
  let userPinned = new Map<string, number>() // id -> step of the pin, since the last boot or rescope
  let loaded = new Map<string, SessionInfo>()
  const pages: SessionInfo[][] = []
  let seen = 0

  const check = (step: number) => {
    for (const [id, pinned, scope] of patch.mock.calls.slice(seen)) {
      const current = loaded.get(id)

      if (pinned && current?.pinned === false && !userPinned.has(id)) {
        problems.push(`(a) step ${step}: PATCH ${id}=true over server pinned=false`)
      }

      // A row with no profile belongs to the active one, whatever name the write resolves it to.
      if (current && (PROFILE[id] ? profileOf(scope) !== PROFILE[id] : profileOf(scope) === 'work')) {
        problems.push(`(c) step ${step}: PATCH ${id} to profile ${String(profileOf(scope))}, row is ${String(PROFILE[id])}`)
      }
    }

    seen = patch.mock.calls.length
  }

  const pinReached = new Map<string, number>() // id -> step a page loaded it after the user's pin

  for (let step = 1; step <= 14; step++) {
    const op = pick(['page', 'page', 'page', 'stale', 'pin', 'pin', 'unpin', 'rescope', 'reject', 'boot'] as const)

    if (op === 'page' || (op === 'stale' && pages.length === 0)) {
      const page = subset().map(id => row(id, pick([true, false, undefined])))
      pages.push(page)
      loaded = new Map(page.map(r => [r.id, r]))
      stores.$sessions.set(page)
    } else if (op === 'stale') {
      const page = pick(pages)
      loaded = new Map(page.map(r => [r.id, r]))
      stores.$sessions.set([...page])
    } else if (op === 'pin') {
      // The sidebar offers "pin" only on a chat that is not pinned already.
      const unpinned = IDS.filter(id => !stores.$pinnedSessionIds.get().includes(id))

      if (unpinned.length === 0) {
        log.push('pin-none')

        continue
      }

      const id = pick(unpinned)
      stores.pinSession(id)
      userPinned.set(id, step)
      pinReached.delete(id)
    } else if (op === 'unpin') {
      const id = pick(IDS)
      stores.unpinSession(id)
      userPinned.delete(id)
      pinReached.delete(id)
    } else if (op === 'reject') {
      patch.mockImplementationOnce(() => Promise.reject(new Error('rejected')))
    } else if (op === 'rescope') {
      const gateway = pick(GATEWAYS)
      window.localStorage.setItem(`${PIN_KEY}.remote.${encodeURIComponent(gateway)}`, JSON.stringify(subset()))
      stores.setConnection(remote(gateway))
      userPinned = new Map()
      pinReached.clear()
      loaded = new Map()
      pages.length = 0
    } else {
      check(step)
      stores = await boot(subset())
      userPinned = new Map()
      pinReached.clear()
      loaded = new Map()
      pages.length = 0
      seen = patch.mock.calls.length
    }

    log.push(op)
    await flush()
    check(step)

    for (const [id, at] of userPinned) {
      if (loaded.has(id) && !pinReached.has(id) && step >= at) {
        pinReached.set(id, step)
      }
    }
  }

  for (const [id, at] of userPinned) {
    const loadedAt = pinReached.get(id)

    if (loadedAt === undefined || loaded.get(id)?.pinned === true) {
      continue
    }

    const pushed = patch.mock.calls.some(([pid, pinned]) => pid === id && pinned)

    if (!pushed) {
      problems.push(`(b) the user's pin of ${id} at step ${at} never reached a PATCH pinned=true`)
    }
  }

  return problems.map(p => `seed ${seed} [${log.join(' ')}]: ${p}`)
}

describe('cached pins never replay over the server; user pins always reach it (model)', () => {
  it('holds for 60 random sequences', async () => {
    const problems: string[] = []

    for (let seed = 1; seed <= 60; seed++) {
      patch.mockReset()
      patch.mockImplementation(() => Promise.resolve({ ok: true }))
      window.localStorage.clear()
      problems.push(...(await runSequence(seed)))
    }

    expect(problems).toEqual([])
  }, 120_000)
})
