import { describe, expect, mock, test } from 'claude-code/testing'

// Founder ruling 17/12/2026: the lane key lives in the Keychain, not in the login-wide environment.
// Every key here is made up. The real Keychain is never asked: process.run is answered below.

const SENTINEL = 'SENTINEL-not-a-secret-9c1e'
const KEYCHAIN_URL = 'https://pi-dev-ops-production.up.railway.app'
const KEYCHAIN_ARGV = ['/usr/bin/security', 'find-generic-password', '-s', 'mc-lane-secret', '-a', 'fleet', '-w']
const TOOL = 'mcp__mission-control__fleet_status'
const NOW = Date.parse('2026-12-29T03:00:00Z')
const SNAPSHOT = {
  machines: [{ host: 'Phills-Mac-mini', status: 'working', last_seen: new Date(NOW - 5000).toISOString(), is_stale: false }],
  agents: [], ships: [], claims: [], degraded: false, errors: [],
}

type Chain = { exitCode: number; stdout: string } | 'refuse'

function harness(on: any, opts: { env?: Record<string, string>; launchd?: Record<string, string>; chain?: Chain; fetchThrows?: string }) {
  const asked: string[][] = []
  const fetches: { url: string; secret: string }[] = []
  const logs: string[] = []
  mock.clock(on, { now: NOW })
  mock.env(on, opts.env ?? {})
  on('session.start', () => ({ cwd: '/w' }))
  on('tool.register', () => ({ value: undefined }))
  on('command.register', () => ({ value: undefined }))
  on('ui.log', ($: unknown, e: { text: string }) => {
    logs.push(e.text)
    return { value: undefined }
  })
  on('process.run', ($: unknown, e: { argv: string[] }) => {
    if (e.argv[0] === '/bin/launchctl') {
      const v = (opts.launchd ?? {})[e.argv[2]]
      return { value: { exitCode: 0, stdout: v === undefined ? '' : `${v}\n`, stderr: '' } }
    }
    asked.push(e.argv)
    const c = opts.chain ?? { exitCode: 44, stdout: '' }
    return c === 'refuse' ? { deny: 'policy' } : { value: { ...c, stderr: '' } }
  })
  on('http.fetch', ($: unknown, e: { url: string; init: { headers: Record<string, string> } }) => {
    fetches.push({ url: e.url, secret: e.init.headers['X-Pi-CEO-Secret'] })
    if (opts.fetchThrows) return { deny: opts.fetchThrows }
    return { value: { status: 200, ok: true, headers: {}, text: JSON.stringify(SNAPSHOT) } }
  })
  return { asked, fetches, logs }
}

const start = ($: any) => $.session.start({ surface: 'terminal', isInteractive: true, cwd: '/w' })
const status = async ($: any) => String((await $.tool.call({ tool: TOOL })).result)
const FOUND = { exitCode: 0, stdout: `${SENTINEL}\n` }

describe('the key comes from the Keychain when nowhere else holds it', () => {
  for (const place of ['env', 'launchd'] as const) {
    test(`address from ${place}: the key is sent as the header and never shown`, async ($, on) => {
      const h = harness(on, { [place]: { MC_LANE_URL: `${KEYCHAIN_URL}/` }, chain: FOUND })
      await start($)
      const out = await status($)
      expect(h.fetches).toEqual([{ url: `${KEYCHAIN_URL}/api/mesh/fleet`, secret: SENTINEL }])
      expect(JSON.parse(out).state).toBe('ok')
      expect(JSON.parse(out).configSource).toBe('keychain')
      expect(h.asked).toEqual([KEYCHAIN_ARGV])
      expect(out.includes(SENTINEL)).toBe(false)
      expect(h.logs.some(l => l.includes('keychain'))).toBe(true)
      expect(h.logs.some(l => l.includes(SENTINEL))).toBe(false)
    })
  }

  for (const url of ['https://elsewhere.example', `${KEYCHAIN_URL}.elsewhere.example`, KEYCHAIN_URL.replace('https', 'http'), undefined]) {
    test(`address ${url ?? 'missing'}: the Keychain is not asked and nothing is sent`, async ($, on) => {
      const h = harness(on, { env: url ? { MC_LANE_URL: url } : {}, chain: FOUND })
      await start($)
      expect(JSON.parse(await status($)).state).toBe('unknown')
      expect(h.asked.length).toBe(0)
      expect(h.fetches.length).toBe(0)
    })
  }

  test('a pair already in the environment wins: the Keychain is not asked', async ($, on) => {
    const h = harness(on, { env: { MC_LANE_URL: KEYCHAIN_URL, MC_LANE_SECRET: 'env-sentinel' }, chain: FOUND })
    await start($)
    expect(JSON.parse(await status($)).configSource).toBe('env')
    expect(h.asked.length).toBe(0)
    expect(h.fetches[0].secret).toBe('env-sentinel')
  })

  test('no item, or a locked Keychain: unknown, says so, sends nothing', async ($, on) => {
    const h = harness(on, { env: { MC_LANE_URL: KEYCHAIN_URL } })
    await start($)
    const s = JSON.parse(await status($))
    expect(s.state).toBe('unknown')
    expect(s.reason).toContain('keychain: no key')
    expect(h.fetches.length).toBe(0)
  })

  test('the Keychain cannot be asked: unknown and unreadable', async ($, on) => {
    const h = harness(on, { env: { MC_LANE_URL: KEYCHAIN_URL }, chain: 'refuse' })
    await start($)
    const s = JSON.parse(await status($))
    expect(s.state).toBe('unknown')
    expect(s.reason).toContain('keychain: unreadable')
    expect(h.fetches.length).toBe(0)
  })

  test('a transport error that quotes the key does not show it', async ($, on) => {
    const h = harness(on, { env: { MC_LANE_URL: KEYCHAIN_URL }, chain: FOUND, fetchThrows: `failed; X-Pi-CEO-Secret: ${SENTINEL}` })
    await start($)
    const out = await status($)
    expect(h.fetches.length).toBe(1)
    expect(out.includes(SENTINEL.slice(0, 8))).toBe(false)
  })
})
