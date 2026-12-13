#!/usr/bin/env node
// Render an inline `visual` block to PNG through Loam's real `/visual-frame.html`,
// real design tokens, active theme (including installed plugin themes and options),
// and local fonts, using the host's headless Chromium over CDP pipes.

import { spawn, spawnSync } from 'node:child_process'
import crypto from 'node:crypto'
import { accessSync, constants as fsConstants, readFileSync } from 'node:fs'
import { mkdir, mkdtemp, readFile, rename, rm, stat, writeFile } from 'node:fs/promises'
import http from 'node:http'
import os from 'node:os'
import path from 'node:path'
import { StringDecoder } from 'node:string_decoder'
import { fileURLToPath, pathToFileURL } from 'node:url'
import vm from 'node:vm'

import { renderVisualFrame, visualFrameHeaders } from './visual-frame.js'
import { loadThemes } from './themes.js'

const SRC_DIR = path.dirname(fileURLToPath(import.meta.url))
const APP_DIR = path.resolve(SRC_DIR, '..')
const PUBLIC_DIR = path.join(APP_DIR, 'public')
const ROOT_DIR = path.resolve(APP_DIR, '..')

const MIN_WIDTH = 280
const MAX_WIDTH = 1400
const PHONE_MAX_WIDTH = 500
const DEFAULT_WIDTH = 760
const PHONE_WIDTH = 390
const PHONE_PAD_X = 14
const PHONE_PAD_Y = 14
const DESKTOP_PAD_X = 20
const DESKTOP_PAD_Y = 16
const MAX_CAPTURE_HEIGHT = 6100
const DEVICE_SCALE = 2
const DEFAULT_TIMEOUT_MS = 35000
// Linux sockaddr_un.sun_path is 108 bytes (107 chars + NUL); full Chromium
// appends `/org.chromium.Chromium.XXXXXX/SingletonSocket` (45 bytes) to TMPDIR.
const MAX_CHROMIUM_TMPDIR = 60

const MIME_BY_EXT = {
  '.css': 'text/css; charset=utf-8',
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.webp': 'image/webp',
  '.woff2': 'font/woff2',
  '.woff': 'font/woff',
}

// Strip an accidental outer ```visual ... ``` (or ~~~visual ... ~~~) fence so
// callers can hand over either the inner body or the whole fenced block.
export function stripVisualFence(raw) {
  const text = String(raw ?? '').replace(/\r\n?/g, '\n')
  const trimmed = text.trim()
  const m = /^(`{3,}|~{3,})[ \t]*visual(?:\b[^\n]*)?\n([\s\S]*)$/i.exec(trimmed)
  if (!m) return text
  const fenceChar = m[1][0]
  const fenceLen = m[1].length
  const rest = m[2]
  const lines = rest.split('\n')
  const closeRe = new RegExp(`^ {0,3}${fenceChar === '`' ? '`' : '~'}{${fenceLen},}[ \\t]*$`)
  if (lines.length && closeRe.test(lines[lines.length - 1])) {
    lines.pop()
  }
  return lines.join('\n')
}

export function parseWidth(raw) {
  if (raw === undefined || raw === null || raw === '') return DEFAULT_WIDTH
  const low = String(raw).trim().toLowerCase()
  if (low === 'desktop') return DEFAULT_WIDTH
  if (low === 'phone' || low === 'mobile') return PHONE_WIDTH
  const n = Number(low)
  if (!Number.isInteger(n) || n < MIN_WIDTH || n > MAX_WIDTH) {
    throw new Error(`width must be "phone", "desktop", or an integer in ${MIN_WIDTH}–${MAX_WIDTH}; got ${JSON.stringify(raw)}.`)
  }
  return n
}

export function parseMode(raw) {
  if (raw === undefined || raw === null || raw === '') return ''
  const low = String(raw).trim().toLowerCase()
  if (low === 'light' || low === 'dark') return low
  throw new Error(`mode must be "light", "dark", or empty (active mode); got ${JSON.stringify(raw)}.`)
}

function isExecutable(filePath) {
  try {
    accessSync(filePath, fsConstants.X_OK)
    return true
  } catch {
    return false
  }
}

function whichBinary(name) {
  if (!name) return null
  if (name.includes('/')) return isExecutable(name) ? name : null
  for (const dir of (process.env.PATH || '/usr/local/bin:/usr/bin:/bin').split(path.delimiter)) {
    if (!dir) continue
    const candidate = path.join(dir, name)
    if (isExecutable(candidate)) return candidate
  }
  return null
}

export function findPreviewChrome(explicit = '') {
  const candidates = [
    explicit,
    process.env.LOAM_VISUAL_CHROME,
    process.env.APP_PREVIEW_CHROME,
    'chromium-headless-shell',
    '/usr/bin/chromium-headless-shell',
    '/usr/local/bin/chromium-headless-shell',
    'chromium',
    'google-chrome',
  ].filter(Boolean)
  for (const cand of candidates) {
    const resolved = whichBinary(cand)
    if (resolved) return resolved
  }
  return null
}

export function resolveAppUrl(explicit) {
  if (explicit === null) return null
  if (typeof explicit === 'string' && explicit.trim()) return explicit.trim().replace(/\/+$/, '')
  if (process.env.LOAM_APP_URL !== undefined) {
    const envUrl = process.env.LOAM_APP_URL.trim()
    return envUrl ? envUrl.replace(/\/+$/, '') : null
  }
  let port = 8081
  try {
    const toml = readFileSync(path.join(ROOT_DIR, 'deploy', 'loam-ui', 'deploy.toml'), 'utf8')
    const m = /^\s*port\s*=\s*(\d+)\s*$/m.exec(toml)
    if (m) port = Number(m[1])
  } catch { /* default 8081 */ }
  return `http://127.0.0.1:${port}`
}

async function fetchWithTimeout(url, ms = 2000) {
  return await fetch(url, { signal: AbortSignal.timeout(ms), redirect: 'manual' })
}

function evaluateAppearanceScript(scriptText, sunJsText) {
  const sandbox = { globalThis: null }
  sandbox.globalThis = sandbox
  const ctx = vm.createContext(sandbox)
  vm.runInContext(sunJsText, ctx, { timeout: 1000 })
  vm.runInContext(scriptText, ctx, { timeout: 1000 })
  return {
    appearance: sandbox.__loamAppearance || null,
    LoamSun: sandbox.LoamSun || null,
  }
}

async function loadAppearanceAndSource(appUrl) {
  const sunJsText = await readFile(path.join(PUBLIC_DIR, 'sun.js'), 'utf8')
  if (appUrl) {
    try {
      const res = await fetchWithTimeout(`${appUrl}/appearance-state.js`, 1500)
      if (res.ok) {
        const scriptText = await res.text()
        const { appearance, LoamSun } = evaluateAppearanceScript(scriptText, sunJsText)
        if (appearance && typeof appearance === 'object') {
          return { source: 'app', appUrl, appearance, LoamSun }
        }
      }
    } catch { /* fall back to local app/ files */ }
  }
  const { themes } = await loadThemes()
  const { LoamSun } = evaluateAppearanceScript('', sunJsText)
  return {
    source: 'local',
    appUrl: null,
    appearance: {
      values: {
        phone: { mode: 'light', theme: 'latte', options: {} },
        desktop: { mode: 'light', theme: 'latte', options: {} },
      },
      available: false,
      themes,
    },
    LoamSun,
  }
}

function resolveModeValue(requestedMode, activePref, location, LoamSun) {
  if (requestedMode === 'light' || requestedMode === 'dark') return requestedMode
  const prefMode = activePref?.mode || 'light'
  if (prefMode === 'dark') return 'dark'
  if (prefMode === 'light') return 'light'
  if (prefMode === 'sun' && LoamSun?.state) {
    try {
      const state = LoamSun.state(Date.now(), location)
      if (state?.mode === 'dark' || state?.mode === 'light') return state.mode
    } catch { /* fall back to light */ }
  }
  return 'light'
}

function resolveThemeAndOptions(requestedTheme, activePref, themes) {
  const available = Array.isArray(themes) && themes.length ? themes : [{ id: 'latte' }, { id: 'plain' }]
  const byId = new Map(available.map((t) => [t.id, t]))
  let look = String(requestedTheme ?? '').trim()
  if (look) {
    if (!byId.has(look)) {
      const names = [...byId.keys()].join(', ')
      throw new Error(`Unknown theme ${JSON.stringify(look)}. Available themes: ${names}.`)
    }
  } else {
    look = byId.has(activePref?.theme) ? activePref.theme : 'latte'
  }
  const themeMeta = byId.get(look) || { id: look }
  const options = {}
  for (const opt of themeMeta.options || []) {
    const val = activePref?.options?.[look]?.[opt.id] || opt.default
    if (val) options[opt.id] = val
  }
  return { look, options }
}

function buildHostHtml({ look, mode, options, width, isPhone }) {
  const padX = isPhone ? PHONE_PAD_X : DESKTOP_PAD_X
  const padY = isPhone ? PHONE_PAD_Y : DESKTOP_PAD_Y
  const colW = isPhone ? width - padX * 2 : width
  const viewportW = isPhone ? width : width + padX * 2
  const groundVar = isPhone ? 'var(--paper-page)' : 'var(--paper-pane)'
  const optAttrs = Object.entries(options)
    .map(([k, v]) => ` data-option-${k.replace(/[^a-z0-9-]/gi, '')}="${String(v).replace(/"/g, '&quot;')}"`)
    .join('')
  const themeFontLink = look !== 'latte' && look !== 'plain' && /^[a-z][a-z0-9-]*$/.test(look)
    ? `<link rel="stylesheet" href="/theme-fonts/${look}.css" />`
    : ''

  return `<!doctype html>
<html lang="en" data-look="${look}" data-theme="${mode}"${optAttrs} style="color-scheme:${mode};">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="color-scheme" content="${mode}" />
  <title>Loam visual preview</title>
  <link rel="stylesheet" href="/fonts/fonts.css" />
  <link rel="stylesheet" href="/tokens.css" />
  <link rel="stylesheet" href="/themes/materials.css" />
  <link rel="stylesheet" href="/themes.css" />
  ${themeFontLink}
  <style>
    html, body {
      margin: 0;
      padding: 0;
      width: ${viewportW}px;
      background: ${groundVar};
      --reading-ground: ${groundVar};
      color: var(--paper-ink);
      overflow: hidden;
    }
    #wrap {
      box-sizing: border-box;
      width: ${viewportW}px;
      padding: ${padY}px ${padX}px;
      --reading-ground: ${groundVar};
      background: ${groundVar};
    }
    #host {
      width: ${colW}px;
      min-width: 0;
      --reading-ground: ${groundVar};
    }
    .reply-visual-frame {
      display: block;
      width: 100%;
      height: 48px;
      border: 0;
      background: transparent;
      color-scheme: ${mode};
      overflow: hidden;
    }
  </style>
</head>
<body>
  <div id="wrap"><div id="host"></div></div>
  <script type="module">
    import { collectVisualTokens, loadThemeFontsCss } from '/reply-visuals.js'

    window.__loamPreviewPromise = (async () => {
      const payload = await (await fetch('/__payload.json')).json()
      const host = document.getElementById('host')
      const iframe = document.createElement('iframe')
      const id = 'preview'
      iframe.className = 'reply-visual-frame'
      iframe.setAttribute('sandbox', 'allow-scripts')
      iframe.setAttribute('scrolling', 'no')
      iframe.src = '/visual-frame.html#v=' + id

      const snap = collectVisualTokens(host)
      const fontsCss = await loadThemeFontsCss(payload.look)

      let lastSize = null
      let settleTimer = null
      let resolveSize
      const sizeSettled = new Promise((resolve) => { resolveSize = resolve })

      const readyPromise = new Promise((resolve) => {
        window.addEventListener('message', (event) => {
          const data = event.data
          if (!data || data.loamVisual !== true || data.id !== id) return
          if (event.source !== iframe.contentWindow) return
          if (data.type === 'ready') {
            resolve()
          } else if (data.type === 'size') {
            const h = Math.max(1, Math.min(6000, Math.ceil(Number(data.height) || 1)))
            iframe.style.height = h + 'px'
            lastSize = {
              height: h,
              canExpand: Boolean(data.canExpand),
              naturalWidth: Number(data.naturalWidth) || 0,
            }
            if (settleTimer) clearTimeout(settleTimer)
            // Wait past visual-frame.js's 60ms re-measure + font load settle.
            settleTimer = setTimeout(() => resolveSize(lastSize), 150)
          }
        })
      })

      host.appendChild(iframe)
      await readyPromise

      iframe.contentWindow.postMessage({
        loamVisual: true,
        id,
        type: 'render',
        html: payload.html,
        tokens: snap.tokens,
        mode: payload.mode,
        fontsCss,
        expanded: false,
      }, '*')

      const size = await Promise.race([
        sizeSettled,
        new Promise((resolve) => setTimeout(() => resolve(lastSize || { height: 48, canExpand: false, naturalWidth: 0 }), 5000)),
      ])
      if (document.fonts?.ready) {
        await Promise.race([document.fonts.ready, new Promise((r) => setTimeout(r, 1000))])
      }
      await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))
      return {
        height: size.height,
        canExpand: size.canExpand,
        naturalWidth: size.naturalWidth,
        columnWidth: ${colW},
        viewportWidth: ${viewportW},
        padY: ${padY},
        mode: payload.mode,
        theme: payload.look,
      }
    })()
  </script>
</body>
</html>`
}

async function startPreviewServer({ html, look, mode, options, width, isPhone, source, appUrl }) {
  const hostHtml = buildHostHtml({ look, mode, options, width, isPhone })
  const payloadJson = JSON.stringify({ html, look, mode, options, width, isPhone })
  let localThemesCss = null

  const server = http.createServer(async (req, res) => {
    try {
      const url = new URL(req.url || '/', 'http://127.0.0.1')
      const pathname = url.pathname

      if (pathname === '/') {
        res.writeHead(200, { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store' })
        res.end(hostHtml)
        return
      }
      if (pathname === '/__payload.json') {
        res.writeHead(200, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' })
        res.end(payloadJson)
        return
      }

      // Proxy from the running Loam app when available so installed plugin
      // themes, fonts, and the deployed visual-frame.html are used verbatim.
      if (source === 'app' && appUrl) {
        const allowedProxy = (
          pathname === '/visual-frame.html'
          || pathname === '/tokens.css'
          || pathname === '/themes.css'
          || pathname === '/themes/materials.css'
          || pathname.startsWith('/fonts/')
          || pathname.startsWith('/theme-fonts/')
          || /^\/api\/plugins\/[a-z0-9-]+\/files\//i.test(pathname)
          || /^\/[a-z0-9-]+\.js$/i.test(pathname)
        )
        if (allowedProxy) {
          const upstream = await fetchWithTimeout(`${appUrl}${pathname}${url.search}`, 4000)
          const headers = {}
          for (const key of ['content-type', 'content-security-policy', 'cache-control', 'referrer-policy', 'permissions-policy', 'x-content-type-options']) {
            const val = upstream.headers.get(key)
            if (val) headers[key] = val
          }
          const buf = Buffer.from(await upstream.arrayBuffer())
          res.writeHead(upstream.status, headers)
          res.end(buf)
          return
        }
      }

      // Local fallback using app/src/visual-frame.js, app/src/themes.js, and app/public/.
      if (pathname === '/visual-frame.html') {
        const nonce = crypto.randomBytes(16).toString('base64')
        res.writeHead(200, visualFrameHeaders(nonce))
        res.end(renderVisualFrame(nonce))
        return
      }
      if (pathname === '/themes.css') {
        if (localThemesCss === null) localThemesCss = (await loadThemes()).css
        res.writeHead(200, { 'content-type': 'text/css; charset=utf-8', 'cache-control': 'no-store' })
        res.end(localThemesCss)
        return
      }
      if (/^\/theme-fonts\/[a-z][a-z0-9-]*\.css$/.test(pathname)) {
        res.writeHead(200, { 'content-type': 'text/css; charset=utf-8', 'cache-control': 'no-store' })
        res.end('')
        return
      }

      // Static file from app/public/.
      const rel = pathname.replace(/^\/+/, '')
      if (!rel || rel.includes('..') || rel.includes('\\')) {
        res.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' })
        res.end('not found')
        return
      }
      const filePath = path.resolve(PUBLIC_DIR, rel)
      if (!filePath.startsWith(PUBLIC_DIR + path.sep)) {
        res.writeHead(403, { 'content-type': 'text/plain; charset=utf-8' })
        res.end('forbidden')
        return
      }
      const buf = await readFile(filePath)
      const ext = path.extname(filePath).toLowerCase()
      res.writeHead(200, { 'content-type': MIME_BY_EXT[ext] || 'application/octet-stream', 'cache-control': 'no-store' })
      res.end(buf)
    } catch {
      res.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' })
      res.end('not found')
    }
  })

  await new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', resolve)
  })
  const addr = server.address()
  return { server, baseUrl: `http://127.0.0.1:${addr.port}` }
}

function defaultOutputPath() {
  const stamp = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 14)
  const rand = crypto.randomBytes(3).toString('hex')
  const name = `visual-${stamp}-${rand}.png`
  const envTmp = (process.env.TMPDIR || '').trim()
  if (envTmp) {
    try {
      accessSync(envTmp, fsConstants.W_OK)
      return path.join(envTmp, name)
    } catch { /* fall through */ }
  }
  return path.join(os.tmpdir(), 'loam-visual-preview', name)
}

function readPngDimensions(buf) {
  if (!buf || buf.length < 24) return { width: 0, height: 0 }
  if (buf.readUInt32BE(0) !== 0x89504e47) return { width: 0, height: 0 }
  return { width: buf.readUInt32BE(16), height: buf.readUInt32BE(20) }
}

async function captureWithChromium({ url, viewportW, mode, isPhone, executable, timeoutMs }) {
  const profileBase = (process.env.TMPDIR && (() => { try { accessSync(process.env.TMPDIR, fsConstants.W_OK); return process.env.TMPDIR } catch { return null } })()) || os.tmpdir()
  const profile = await mkdtemp(path.join(profileBase, 'loam-vprev-'))
  // Full Chromium (unlike chromium-headless-shell) binds a ProcessSingleton
  // Unix socket under $TMPDIR/org.chromium.Chromium.XXXXXX/SingletonSocket.
  // When `profile` exceeds Linux's sun_path budget, give Chromium a short
  // scratch TMPDIR (removed in finally) so nested TMPDIRs never abort startup.
  let chromiumTmp = profile
  let extraTmp = null
  if (Buffer.byteLength(profile) > MAX_CHROMIUM_TMPDIR) {
    for (const candidate of ['/tmp', os.tmpdir()]) {
      if (Buffer.byteLength(candidate) > MAX_CHROMIUM_TMPDIR - 12) continue
      try {
        accessSync(candidate, fsConstants.W_OK)
        extraTmp = await mkdtemp(path.join(candidate, 'lv-'))
        chromiumTmp = extraTmp
        break
      } catch { /* try next */ }
    }
  }
  let child, timer, next = 0, buffered = '', stderrTail = '', failed = false
  const pending = new Map()
  const decoder = new StringDecoder('utf8')

  const fail = (error) => {
    if (failed) return
    failed = true
    for (const task of pending.values()) task.reject(error)
    pending.clear()
  }

  const withStderr = (msg) => {
    const fatal = stderrTail.split('\n').map((l) => l.trim()).find((l) => /FATAL:|ERROR:.*Singleton/i.test(l))
    return fatal ? `${msg} (${fatal})` : msg
  }

  try {
    const env = {
      PATH: process.env.PATH || '/usr/local/bin:/usr/bin:/bin',
      LANG: 'C.UTF-8',
      TMPDIR: chromiumTmp,
      XDG_CACHE_HOME: profile,
      XDG_CONFIG_HOME: profile,
    }
    for (const key of ['LD_LIBRARY_PATH', 'FONTCONFIG_PATH', 'FONTCONFIG_FILE']) {
      if (process.env[key]) env[key] = process.env[key]
    }
    const args = [
      '--headless',
      '--no-sandbox',
      '--disable-gpu',
      '--disable-dev-shm-usage',
      '--hide-scrollbars',
      '--mute-audio',
      '--disable-background-networking',
      '--disable-component-update',
      '--disable-sync',
      '--disable-extensions',
      '--no-first-run',
      '--no-default-browser-check',
      '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
      `--user-data-dir=${profile}`,
      '--remote-debugging-pipe',
      'about:blank',
    ]
    const hasChoom = Boolean(whichBinary('choom'))
    child = hasChoom
      ? spawn('choom', ['-n', '800', '--', executable, ...args], { detached: true, stdio: ['ignore', 'ignore', 'pipe', 'pipe', 'pipe'], env })
      : spawn(executable, args, { detached: true, stdio: ['ignore', 'ignore', 'pipe', 'pipe', 'pipe'], env })

    child.stdio[2].on('error', () => {})
    child.stdio[2].on('data', (chunk) => {
      stderrTail = (stderrTail + chunk.toString('utf8')).slice(-1200)
    })
    child.on('error', (err) => fail(new Error(`Visual preview browser failed to start: ${err.message}`)))
    child.on('exit', () => fail(new Error(withStderr('Visual preview browser exited unexpectedly.'))))
    child.stdio[3].on('error', () => fail(new Error(withStderr('Visual preview pipe closed.'))))
    child.stdio[4].on('error', () => fail(new Error(withStderr('Visual preview pipe closed.'))))
    child.stdio[4].on('data', (chunk) => {
      buffered += decoder.write(chunk)
      let end
      while ((end = buffered.indexOf('\0')) >= 0) {
        const raw = buffered.slice(0, end)
        buffered = buffered.slice(end + 1)
        let msg
        try { msg = JSON.parse(raw) } catch { continue }
        if (msg.id) {
          const task = pending.get(msg.id)
          pending.delete(msg.id)
          if (msg.error) task?.reject(new Error(`Visual preview CDP error: ${msg.error.message || 'unknown'}`))
          else task?.resolve(msg.result)
        }
      }
    })

    const command = (method, params = {}, sessionId) => new Promise((resolve, reject) => {
      if (failed) return reject(new Error('Visual preview browser is unavailable.'))
      const id = ++next
      pending.set(id, { resolve, reject })
      child.stdio[3].write(
        JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }) + '\0',
        (err) => { if (err) fail(new Error('Visual preview pipe closed.')) },
      )
    })

    timer = setTimeout(() => fail(new Error('Visual preview timed out.')), timeoutMs)
    await command('Browser.getVersion')
    const { targetId } = await command('Target.createTarget', { url: 'about:blank' })
    const { sessionId } = await command('Target.attachToTarget', { targetId, flatten: true })
    const send = (method, params) => command(method, params, sessionId)

    await send('Page.enable')
    await send('Emulation.setDeviceMetricsOverride', {
      width: viewportW,
      height: 800,
      deviceScaleFactor: DEVICE_SCALE,
      mobile: isPhone,
    })
    await send('Emulation.setEmulatedMedia', {
      features: [
        { name: 'prefers-reduced-motion', value: 'reduce' },
        { name: 'prefers-color-scheme', value: mode },
      ],
    })

    const nav = await send('Page.navigate', { url })
    if (nav.errorText) throw new Error(`Visual preview navigation failed: ${nav.errorText}`)

    const waited = await send('Runtime.evaluate', {
      expression: `(async () => {
        const deadline = Date.now() + ${Math.max(2000, timeoutMs - 3000)};
        while (!window.__loamPreviewPromise) {
          if (Date.now() > deadline) throw new Error('Preview harness did not initialize');
          await new Promise(r => setTimeout(r, 20));
        }
        return await window.__loamPreviewPromise;
      })()`,
      awaitPromise: true,
      returnByValue: true,
    })
    if (waited.exceptionDetails) {
      throw new Error(`Visual preview render failed: ${waited.exceptionDetails.text || 'unknown error'}`)
    }
    const metrics = waited.result?.value
    if (!metrics || typeof metrics.height !== 'number') {
      throw new Error('Visual preview did not report frame metrics.')
    }

    const totalHeight = Math.max(40, Math.min(MAX_CAPTURE_HEIGHT, Math.ceil(metrics.height + metrics.padY * 2)))
    await send('Emulation.setDeviceMetricsOverride', {
      width: viewportW,
      height: totalHeight,
      deviceScaleFactor: DEVICE_SCALE,
      mobile: isPhone,
    })
    await send('Runtime.evaluate', {
      expression: 'new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))',
      awaitPromise: true,
    })

    const shot = await send('Page.captureScreenshot', { format: 'png' })
    const png = Buffer.from(shot.data || '', 'base64')
    if (png.length < 24 || png.readUInt32BE(0) !== 0x89504e47) {
      throw new Error('Visual preview did not produce a valid PNG.')
    }
    return { png, metrics }
  } finally {
    clearTimeout(timer)
    fail(new Error('Visual preview finished.'))
    if (child?.pid) {
      try { process.kill(-child.pid, 'SIGKILL') } catch { /* already gone */ }
    }
    await rm(profile, { recursive: true, force: true }).catch(() => {})
    if (extraTmp) {
      await rm(extraTmp, { recursive: true, force: true }).catch(() => {})
    }
  }
}

export async function renderVisualPreview({
  html,
  width = DEFAULT_WIDTH,
  mode = '',
  theme = '',
  outputPath = '',
  appUrl = undefined,
  chrome = '',
  timeoutMs = DEFAULT_TIMEOUT_MS,
} = {}) {
  const cleanedHtml = stripVisualFence(html)
  if (!cleanedHtml.trim()) {
    throw new Error('Visual body is empty.')
  }
  const parsedWidth = parseWidth(width)
  const parsedMode = parseMode(mode)
  const isPhone = parsedWidth <= PHONE_MAX_WIDTH

  const executable = findPreviewChrome(chrome)
  if (!executable) {
    throw new Error('No headless Chromium binary found (checked chromium-headless-shell, chromium, and google-chrome); no preview image was rendered.')
  }

  const resolvedUrl = resolveAppUrl(appUrl)
  const { source, appUrl: liveUrl, appearance, LoamSun } = await loadAppearanceAndSource(resolvedUrl)
  const deviceKind = isPhone ? 'phone' : 'desktop'
  const activePref = appearance?.values?.[deviceKind] || appearance?.values?.desktop || {}
  const resolvedMode = resolveModeValue(parsedMode, activePref, appearance?.values?.location, LoamSun)
  const { look, options } = resolveThemeAndOptions(theme, activePref, appearance?.themes)

  const targetPath = outputPath ? path.resolve(outputPath) : defaultOutputPath()
  try {
    const st = await stat(targetPath)
    if (st.isDirectory()) throw new Error(`output_path ${JSON.stringify(targetPath)} is a directory.`)
  } catch (err) {
    if (err?.code !== 'ENOENT') throw err
  }
  await mkdir(path.dirname(targetPath), { recursive: true })

  const { server, baseUrl } = await startPreviewServer({
    html: cleanedHtml,
    look,
    mode: resolvedMode,
    options,
    width: parsedWidth,
    isPhone,
    source,
    appUrl: liveUrl,
  })
  try {
    const viewportW = isPhone ? parsedWidth : parsedWidth + DESKTOP_PAD_X * 2
    const { png, metrics } = await captureWithChromium({
      url: `${baseUrl}/`,
      viewportW,
      mode: resolvedMode,
      isPhone,
      executable,
      timeoutMs,
    })
    const tmpOut = `${targetPath}.${process.pid}.${crypto.randomBytes(3).toString('hex')}.tmp`
    await writeFile(tmpOut, png)
    await rename(tmpOut, targetPath)
    const dims = readPngDimensions(png)
    return {
      ok: true,
      path: targetPath,
      width: parsedWidth,
      column_width: metrics.columnWidth,
      height: metrics.height,
      image_width: dims.width,
      image_height: dims.height,
      mode: resolvedMode,
      theme: look,
      can_expand: Boolean(metrics.canExpand),
      natural_width: Number(metrics.naturalWidth) || 0,
      source,
    }
  } finally {
    await new Promise((resolve) => server.close(resolve))
  }
}

function usageText() {
  return `Usage: loam visual [preview] [options]

Render an inline \`visual\` block body to a PNG image through Loam's real
visual frame, design tokens, active theme and fonts. Reads markup from stdin
unless --html or --file is given.

Options:
  --width <px|phone|desktop>  Column width (default: 760; phone = 390, desktop = 760)
  --mode <light|dark>         Colour mode (default: owner's active mode right now)
  --theme <id>                Theme id (default: owner's active theme)
  --out <path>                Write PNG to this path (default: temp file)
  --file <path>               Read visual markup from a file
  --html <markup>             Pass visual markup directly
  --app-url <url>             Override running Loam app URL
  --chrome <path>             Override Chromium executable
  -h, --help                  Show this help
`
}

async function readStdin() {
  if (process.stdin.isTTY) return ''
  const chunks = []
  for await (const chunk of process.stdin) chunks.push(chunk)
  return Buffer.concat(chunks).toString('utf8')
}

async function runCli(argv) {
  const args = [...argv]
  if (args[0] === 'preview') args.shift()
  let width = DEFAULT_WIDTH
  let mode = ''
  let theme = ''
  let outputPath = ''
  let filePath = ''
  let htmlArg = null
  let appUrl
  let chrome = ''

  for (let i = 0; i < args.length; i += 1) {
    const a = args[i]
    if (a === '-h' || a === '--help' || a === 'help') {
      process.stdout.write(usageText())
      return 0
    }
    const nextVal = () => {
      if (i + 1 >= args.length) throw new Error(`Missing value after ${a}.`)
      i += 1
      return args[i]
    }
    if (a === '--width' || a === '-w') width = nextVal()
    else if (a.startsWith('--width=')) width = a.slice('--width='.length)
    else if (a === '--mode' || a === '-m') mode = nextVal()
    else if (a.startsWith('--mode=')) mode = a.slice('--mode='.length)
    else if (a === '--theme' || a === '-t') theme = nextVal()
    else if (a.startsWith('--theme=')) theme = a.slice('--theme='.length)
    else if (a === '--out' || a === '-o') outputPath = nextVal()
    else if (a.startsWith('--out=')) outputPath = a.slice('--out='.length)
    else if (a === '--file' || a === '-f') filePath = nextVal()
    else if (a.startsWith('--file=')) filePath = a.slice('--file='.length)
    else if (a === '--html') htmlArg = nextVal()
    else if (a.startsWith('--html=')) htmlArg = a.slice('--html='.length)
    else if (a === '--app-url') appUrl = nextVal()
    else if (a.startsWith('--app-url=')) appUrl = a.slice('--app-url='.length)
    else if (a === '--chrome') chrome = nextVal()
    else if (a.startsWith('--chrome=')) chrome = a.slice('--chrome='.length)
    else throw new Error(`Unknown option: ${a}`)
  }

  let html
  if (htmlArg !== null) html = htmlArg
  else if (filePath) html = await readFile(filePath, 'utf8')
  else html = await readStdin()

  const result = await renderVisualPreview({
    html,
    width,
    mode,
    theme,
    outputPath,
    appUrl,
    chrome,
  })
  process.stdout.write(JSON.stringify(result, null, 2) + '\n')
  return 0
}

if (process.argv[1] && pathToFileURL(path.resolve(process.argv[1])).href === import.meta.url) {
  runCli(process.argv.slice(2)).then(
    (code) => process.exit(code),
    (err) => {
      process.stdout.write(JSON.stringify({ ok: false, error: err?.message || String(err) }, null, 2) + '\n')
      process.exit(1)
    },
  )
}
