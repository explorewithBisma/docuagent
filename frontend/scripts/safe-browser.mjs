// SAFE browser checks. A browser check must NEVER be able to reach the real backend (port 8000), a real database or a real AI model.
// Why: a check once left a mocked request unanswered; closing the page released it to the real backend and spent real AI quota.
//
// Independent layers, so no single mistake can leak a request:
//   1. The app under test is its own Vite server (random port, own cache folder) whose VITE_API_URL points at a throwaway STUB server.
//      The stub has no AI, no database and no keys. The code under test does not even know the real backend's address.
//   2. Chrome itself cannot connect anywhere else: it is started with a TRIPWIRE proxy for every address except the app and the stub,
//      loopback included. This holds even if request interception is off or released.
//   3. Request interception: every request that is not for the app's own files is answered by the scenario's mock or aborted.
//   4. page.close() is safe by itself: it aborts held requests (used to show a "busy" page) AND waits until the network is quiet, because
//      aborting one makes the app send follow-up requests, and closing while those are in flight would release them. finish() closes the same way.
//   5. finish() exits with code 2 if the stub or the tripwire received anything, or any request was blocked or unmocked.
import { existsSync, mkdtempSync, rmSync } from 'node:fs'
import { createServer } from 'node:http'
import net from 'node:net'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import puppeteer from 'puppeteer-core'
import { createServer as createViteServer } from 'vite'

const FRONTEND = fileURLToPath(new URL('..', import.meta.url))
const FORBIDDEN_PORTS = new Set(['8000', '5173']) // the real backend and the real dev server
const CHROME = [
  process.env.CHROME_PATH,
  'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
  'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/usr/bin/google-chrome',
].find((path) => path && existsSync(path))

export const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

function freePort() {
  return new Promise((resolve, reject) => {
    const probe = net.createServer()
    probe.once('error', reject)
    probe.listen(0, '127.0.0.1', () => {
      const { port } = probe.address()
      probe.close(() => resolve(port))
    })
  })
}

/** An HTTP server that records everything it receives and never does anything with it. */
async function tripwire(hits, wanted = () => true) {
  const record = (what) => wanted(what) && hits.push(what)
  const server = createServer((req, res) => {
    record(`${req.method} ${req.url}`)
    res.writeHead(599, { 'access-control-allow-origin': '*' })
    res.end('blocked by the browser-check tripwire')
  })
  server.on('connect', (req, socket) => {
    record(`CONNECT ${req.url}`)
    socket.destroy()
  })
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
  return { server, port: server.address().port }
}

const close = (server) =>
  new Promise((resolve) => {
    server.closeAllConnections?.()
    server.close(resolve)
  })

export async function startSafeApp() {
  if (!CHROME) throw new Error('Chrome was not found. Set CHROME_PATH to the browser executable.')
  const stubHits = [] // a mocked request never reaches the stub: anything here is a leak
  const proxyHits = [] // a local request that tried to go somewhere it must not
  const violations = [] // blocked or unmocked requests seen by interception

  const stub = await tripwire(stubHits)
  // Chrome's own background traffic (updates etc.) also meets the proxy and is dropped there; only local targets count as a leak
  const proxy = await tripwire(proxyHits, (what) => /\/\/(localhost|127\.0\.0\.1|\[::1\])|^CONNECT (localhost|127\.0\.0\.1|\[::1\])/.test(what))
  const appPort = await freePort()
  if ([appPort, stub.port].some((port) => FORBIDDEN_PORTS.has(String(port)))) throw new Error('picked a forbidden port, run again')
  const API = `http://localhost:${stub.port}`
  const APP = `http://localhost:${appPort}`

  process.env.VITE_API_URL = API // wins over any .env file
  const cacheDir = mkdtempSync(join(tmpdir(), 'browser-check-vite-'))
  const vite = await createViteServer({ root: FRONTEND, cacheDir, logLevel: 'error', server: { port: appPort, strictPort: true } })
  await vite.listen()

  const stopServers = async () => {
    await vite.close()
    await close(stub.server)
    await close(proxy.server)
    rmSync(cacheDir, { recursive: true, force: true })
  }

  // the app we are about to drive must have been built with the STUB's address, never the real backend's
  const client = await (await fetch(`${APP}/src/api/client.ts`)).text()
  const injected = /"VITE_API_URL":\s*"([^"]*)"/.exec(client)?.[1]
  if (injected !== API) {
    await stopServers()
    throw new Error(`SAFETY: the app under test is not pointed at the stub (${API}); refusing to run`)
  }

  const browser = await puppeteer.launch({
    executablePath: CHROME,
    headless: true,
    args: [
      '--no-sandbox',
      `--proxy-server=http://127.0.0.1:${proxy.port}`,
      // <-loopback> removes Chrome's built-in "never proxy localhost", so ONLY these two ports are reachable directly
      `--proxy-bypass-list=<-loopback>;localhost:${appPort};localhost:${stub.port}`,
    ],
  })
  const pages = []

  /** A page whose every request is controlled. `mock(req, url, ctx)` answers API requests and returns true when it did. */
  async function newPage({ width = 375, height = 667, mock = () => false, interceptForSelftest = true } = {}) {
    const page = await browser.newPage()
    await page.setViewport({ width, height, deviceScaleFactor: 2, isMobile: width < 768, hasTouch: width < 768 })
    if (interceptForSelftest) await page.setRequestInterception(true) // false only in the self-test, to prove layer 2 on its own
    const held = []
    const cors = { 'access-control-allow-origin': APP, 'access-control-allow-headers': 'content-type', 'access-control-allow-methods': 'GET,POST,PATCH,OPTIONS' }
    const ctx = {
      /** Keeps a request unanswered, to show a busy state. It is aborted before the page closes. */
      hold: (req) => held.push(req),
      respond: (req, status, body) => req.respond({ status, contentType: 'application/json', headers: cors, body: JSON.stringify(body) }),
    }
    if (interceptForSelftest) page.on('request', (req) => {
      if (req.isInterceptResolutionHandled()) return
      const url = new URL(req.url())
      if (['data:', 'blob:', 'about:'].includes(url.protocol) || url.origin === APP) return void req.continue()
      if (url.origin !== API || FORBIDDEN_PORTS.has(url.port)) {
        violations.push(`blocked ${req.method()} ${req.url()}`)
        return void req.abort('blockedbyclient')
      }
      if (req.method() === 'OPTIONS') return void req.respond({ status: 204, headers: cors })
      if (!mock(req, url, ctx)) {
        violations.push(`unmocked ${req.method()} ${url.pathname}`)
        req.abort('blockedbyclient')
      }
    })

    page.releaseHeld = async () => {
      for (const req of held.splice(0)) if (!req.isInterceptResolutionHandled()) await req.abort('failed').catch(() => {})
    }
    const rawClose = page.close.bind(page)
    page.close = async () => {
      if (page.isClosed()) return
      for (let round = 0; round < 5; round++) {
        await page.releaseHeld()
        await page.waitForNetworkIdle({ idleTime: 400, timeout: 3000 }).catch(() => {})
        if (held.length === 0) break // nothing new was held while the app reacted
      }
      await page.releaseHeld()
      await rawClose()
    }
    page.closeWithoutReleasingForSelftest = rawClose // only the self-test uses this, to prove such a leak is caught
    pages.push(page)
    return page
  }

  /** Closes everything and reports. Sets exit code 2 if anything left the browser that should not have. */
  async function finish() {
    for (const page of pages) await page.close().catch(() => {}) // closing the browser would release what is still in flight
    await browser.close()
    await sleep(300) // a leaked request arrives within milliseconds
    await stopServers()
    const leaked = stubHits.length + proxyHits.length > 0
    console.log(`SAFETY: stub received ${stubHits.length}, tripwire proxy caught ${proxyHits.length}, blocked/unmocked ${violations.length}`)
    if (leaked || violations.length) {
      console.log(JSON.stringify({ stubHits, proxyHits, violations }, null, 1))
      process.exitCode = 2
    }
    return { leaked, stubHits, proxyHits, violations }
  }

  return { APP, API, newPage, finish, stubHits, proxyHits, violations }
}
