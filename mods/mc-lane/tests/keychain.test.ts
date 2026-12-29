import { describe, expect, mock, test } from 'claude-code/testing'

// Founder ruling 17/12/2026: the lane key lives in the Keychain, not in the login-wide environment.
// The address rules are tested in mods/mission-control/tests/keychain.test.ts (same lane_config.ts,
// kept identical by tests/test_mods_lane_config_parity.py). Here: this mod's own wiring.
// Every key is made up and the real Keychain is never asked.

const SENTINEL = 'SENTINEL-not-a-secret-9c1e'
const URL_ = 'https://pi-dev-ops-production.up.railway.app'
const HOST = 'Phills-Mac-mini'

function harness(on: any, opts: { env: Record<string, string>; chain: () => { exitCode: number; stdout: string } }) {
  const posts: { url: string; secret: string; host: string; kinds: string[] }[] = []
  const logs: string[] = []
  const asked: string[] = []
  const clock = mock.clock(on, { now: 1_700_000_000_000 })
  mock.env(on, opts.env)
  mock.store(on, {})
  on('session.id', () => ({ value: 'sess-1' }))
  on('session.repo', () => ({ value: { root: '/w', remote: 'https://github.com/CleanExpo/Pi-Dev-Ops.git', internal: false } }))
  on('session.model', () => ({ value: 'claude-opus-5-5' }))
  on('session.start', () => ({ cwd: '/w' }))
  on('session.measure', ($: unknown, e: unknown) => e)
  on('session.end', () => ({}))
  on('ui.status', () => ({ value: undefined }))
  on('ui.log', ($: unknown, e: { text: string }) => {
    logs.push(e.text)
    return { value: undefined }
  })
  on('process.run', ($: unknown, e: { argv: string[] }) => {
    asked.push(e.argv[0])
    if (e.argv[0] === '/bin/launchctl') return { value: { exitCode: 0, stdout: '', stderr: '' } }
    return { value: { ...opts.chain(), stderr: '' } }
  })
  on('http.fetch', ($: unknown, e: { url: string; init: { headers: Record<string, string>; body: string } }) => {
    const body = JSON.parse(e.init.body) as { host: string; events: { kind: string; session_id: string; seq: number }[] }
    posts.push({ url: e.url, secret: e.init.headers['X-Pi-CEO-Secret'], host: body.host, kinds: body.events.map(x => x.kind) })
    const acked: Record<string, number> = {}
    for (const ev of body.events) acked[ev.session_id] = ev.seq
    return { value: { status: 200, ok: true, headers: {}, text: JSON.stringify({ ok: true, acked }) } }
  })
  return { posts, logs, asked, clock }
}

const start = ($: any) => $.session.start({ surface: 'terminal', isInteractive: true, cwd: '/w' })

describe('the key comes from the Keychain when nowhere else holds it', () => {
  test('reports with the Keychain key and never logs it', async ($, on) => {
    const h = harness(on, { env: { MC_LANE_URL: URL_, MC_LANE_HOST: HOST }, chain: () => ({ exitCode: 0, stdout: `${SENTINEL}\n` }) })
    await start($)
    await h.clock.advance(5_000)
    expect(h.posts).toEqual([{ url: `${URL_}/api/mesh/lane-events`, secret: SENTINEL, host: HOST, kinds: ['session_start'] }])
    expect(h.logs.some(l => l.includes('keychain'))).toBe(true)
    expect(h.logs.some(l => l.includes(SENTINEL))).toBe(false)
  })

  test('locked at first, unlocked later: picked up on the retry, session_start sent once', async ($, on) => {
    let open = false
    const h = harness(on, {
      env: { MC_LANE_URL: URL_, MC_LANE_HOST: HOST },
      chain: () => (open ? { exitCode: 0, stdout: `${SENTINEL}\n` } : { exitCode: 36, stdout: '' }),
    })
    await start($)
    await h.clock.advance(5_000)
    expect(h.posts.length).toBe(0)
    expect(h.logs.some(l => l.includes('keychain: no key'))).toBe(true)
    open = true
    await h.clock.advance(35_000)
    expect(h.posts.flatMap(p => p.kinds).filter(k => k === 'session_start').length).toBe(1)
  })

  test('another address: the Keychain is not asked and nothing is sent', async ($, on) => {
    const h = harness(on, { env: { MC_LANE_URL: 'https://elsewhere.example' }, chain: () => ({ exitCode: 0, stdout: `${SENTINEL}\n` }) })
    await start($)
    await h.clock.advance(40_000)
    expect(h.posts.length).toBe(0)
    expect(h.asked.includes('/usr/bin/security')).toBe(false)
  })
})
