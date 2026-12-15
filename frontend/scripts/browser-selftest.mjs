// Proves the safety layers of safe-browser.mjs hold, and that a leak would be noticed. Exit code 0 only when every check passes.
// It sends deliberate "bad" requests; they are caught here, so this script ends with its own verdict, not with finish()'s exit code.
import { createServer } from 'node:http'
import { sleep, startSafeApp } from './safe-browser.mjs'

const app = await startSafeApp()
const QUIET = `${app.APP}/src/api/client.ts` // no API calls of its own (for the page without interception)
const HOME = `${app.APP}/` // the real app page: held requests escape from it on close (a plain file page does not show the bug)
const checks = []
const check = (name, ok) => checks.push([name, ok])
const attempt = (page, url, init) => page.evaluate((u, i) => fetch(u, i).then((r) => `status ${r.status}`, () => 'failed'), url, init)

// a stand-in for the real backend, on its own port
const decoyHits = []
const decoy = createServer((req, res) => {
  decoyHits.push(req.url)
  res.writeHead(200, { 'access-control-allow-origin': '*' })
  res.end('reached')
})
await new Promise((resolve) => decoy.listen(0, '127.0.0.1', resolve))
const DECOY = `http://localhost:${decoy.address().port}`

try {
  // 1. with NO request interception at all, Chrome still cannot reach another local port
  const raw = await app.newPage({ interceptForSelftest: false })
  await raw.goto(QUIET, { waitUntil: 'domcontentloaded' })
  const direct = await attempt(raw, `${DECOY}/canary`)
  await sleep(300)
  check('without interception, a request to another local port never arrives', decoyHits.length === 0 && direct !== 'reached')
  check('...and the tripwire proxy noticed the attempt', app.proxyHits.some((hit) => hit.includes('/canary')))
  await raw.close()

  // only go on to name port 8000 once layer 2 is proven
  if (checks.every(([, ok]) => ok)) {
    const mock = (req, url, ctx) => {
      if (url.pathname === '/health') ctx.respond(req, 200, { status: 'ok' })
      else if (url.pathname === '/agent/chat') ctx.hold(req)
      else return false
      return true
    }
    const post = { method: 'POST', body: '{}' }

    // 2. interception blocks the real backend's port and unmocked API requests
    const page = await app.newPage({ mock })
    await page.goto(HOME, { waitUntil: 'networkidle0' })
    check('port 8000 is blocked', (await attempt(page, 'http://localhost:8000/__browser_check_selftest__')) === 'failed' && app.violations.some((v) => v.includes(':8000')))
    check('an unmocked API request is blocked and recorded', (await attempt(page, `${app.API}/not-mocked`)) === 'failed' && app.violations.some((v) => v.includes('/not-mocked')))

    // 3. a held request does not escape when the page is closed
    await page.evaluate((url, init) => void fetch(url, init).catch(() => {}), `${app.API}/agent/chat`, post)
    await sleep(300)
    await page.close()
    await sleep(500)
    check('closing a page with a held request sends nothing', app.stubHits.length === 0)

    // 3b. aborting a held request makes an app send follow-ups (re-reading the chat): closing must not release those either
    for (let round = 0; round < 3; round++) {
      const chatty = await app.newPage({ mock })
      await chatty.goto(HOME, { waitUntil: 'networkidle0' })
      await chatty.evaluate((api) => {
        void fetch(`${api}/agent/chat`, { method: 'POST', body: '{}' }).catch(async () => {
          for (let i = 0; i < 20; i++) await fetch(`${api}/health?follow-up=${i}`).catch(() => {})
        })
      }, app.API)
      await sleep(300)
      await chatty.close()
      await sleep(500)
    }
    check('follow-up requests after an aborted held request do not escape on close', app.stubHits.length === 0)

    // 4. the original bug on purpose (close without releasing): the stub must notice it
    const bad = await app.newPage({ mock })
    await bad.goto(HOME, { waitUntil: 'networkidle0' })
    await bad.evaluate((url, init) => void fetch(url, init).catch(() => {}), `${app.API}/agent/chat`, post)
    await sleep(300)
    await bad.closeWithoutReleasingForSelftest()
    await sleep(500)
    check('the old leak, forced on purpose, is detected by the stub', app.stubHits.some((hit) => hit.includes('/agent/chat')))

    // 5. a held request on a page nobody closed is released safely by finish()
    const forgotten = await app.newPage({ mock })
    await forgotten.goto(HOME, { waitUntil: 'networkidle0' })
    await forgotten.evaluate((url) => void fetch(url, { method: 'POST', body: 'forgotten' }).catch(() => {}), `${app.API}/agent/chat`)
    await sleep(300)
  }
} finally {
  const before = app.stubHits.length
  const result = await app.finish()
  check('finish() releases held requests before closing the browser', result.stubHits.length === before)
  decoy.closeAllConnections()
  decoy.close()
}

for (const [name, ok] of checks) console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}`)
const passed = checks.length === 8 && checks.every(([, ok]) => ok)
console.log(passed ? 'SELFTEST PASSED (the "violations" listed above were deliberate)' : 'SELFTEST FAILED')
process.exitCode = passed ? 0 : 1
