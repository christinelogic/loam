// Real Chromium proof and browser test for the Loam app-page contract
// (`/loam-app.css`, `/loam-app.js`, and `window.loam` host verbs).
// Uses a throwaway app served at `/x/field-notes/` under a strict CSP
// with zero hand-copied token fallbacks and zero per-plugin `page/main.js`.
import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { oneProductFixture } from './one-product-fixture.mjs'
import { filesHost } from './files-host.js'
import { installListedTheme } from './listed-themes.mjs'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const out = process.env.APP_PAGE_EVIDENCE
if (out) await mkdir(out, { recursive: true })

const json = (res, body, status = 200) => {
  res.writeHead(status, { 'content-type': 'application/json' })
  res.end(JSON.stringify(body))
}

const APP_ROOT = '/x/field-notes/'
const STRICT_CSP = "default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self' data:; img-src 'self' data:; connect-src 'self'; frame-ancestors 'self'"

const THROWAWAY_HTML = `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover" />
  <title>Field Notes</title>
  <link rel="stylesheet" href="/loam-app.css" />
  <script src="/loam-app.js"></script>
  <link rel="stylesheet" href="app.css" />
</head>
<body>
  <main class="shell">
    <header class="hero">
      <div class="hero-copy">
        <p class="eyebrow" id="meta-line">Field Notes</p>
        <h1>Morning trail log</h1>
        <p class="lead">Built solely with <code>/loam-app.css</code>, <code>/loam-app.js</code>, and Loam’s live tokens — no fallback colours, no route strings, no plugin page bridge.</p>
      </div>
      <div class="badge" id="theme-badge">
        <span class="badge-dot" aria-hidden="true"></span>
        <span id="theme-label">latte · light</span>
      </div>
    </header>

    <section class="grid" aria-label="Today’s checks">
      <article class="card">
        <p class="kicker">Surface</p>
        <p class="metric">14.2 km</p>
        <p class="sub">Ridge loop · clear light</p>
      </article>
      <article class="card">
        <p class="kicker">Frame</p>
        <p class="metric" id="frame-label">standalone</p>
        <p class="sub" id="changes-label">0 live switches</p>
      </article>
    </section>

    <section class="card panel" aria-label="Loam links">
      <div class="panel-head">
        <h2>Connected in Loam</h2>
        <span class="pill-tag">Host verbs</span>
      </div>
      <div class="actions">
        <button type="button" class="btn primary" id="open-file">Open plan note</button>
        <button type="button" class="btn secondary" id="open-thread">Open thread</button>
        <button type="button" class="btn ghost" id="open-settings">Appearance</button>
        <button type="button" class="btn ghost" id="start-draft">Ask Sprout</button>
      </div>
      <div class="links">
        <a id="file-anchor" class="note-link">Read full plan in Files →</a>
        <a id="thread-anchor" class="note-link">Jump to A quieter week →</a>
        <button type="button" class="link-btn" id="open-missing">Open missing file</button>
      </div>
    </section>
  </main>
  <script src="app.js"></script>
</body>
</html>
`

// Uses ONLY documented Loam tokens — zero literal colours or hex fallbacks.
const THROWAWAY_CSS = `*, *::before, *::after { box-sizing: border-box; }
html, body { margin: 0; padding: 0; }
body {
  font-size: var(--type-body);
  line-height: 1.5;
  -webkit-font-smoothing: antialiased;
}
.shell {
  max-width: 720px;
  margin: 0 auto;
  padding: calc(var(--space-xl) + var(--loam-safe-top))
           calc(var(--space-lg) + var(--loam-safe-right))
           calc(var(--space-2xl) + var(--loam-safe-bottom))
           calc(var(--space-lg) + var(--loam-safe-left));
  display: flex;
  flex-direction: column;
  gap: var(--space-lg);
}
.hero {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-md);
}
.hero-copy { flex: 1 1 280px; min-width: 0; }
.eyebrow, .kicker {
  margin: 0;
  font-size: var(--type-caption);
  letter-spacing: 0.08em;
  text-transform: uppercase;
  font-weight: 600;
  color: var(--paper-ink-3);
}
h1 {
  margin: var(--space-xs) 0 0;
  font-family: var(--font-display);
  font-size: 32px;
  font-weight: 400;
  line-height: 1.1;
  color: var(--paper-ink);
}
h2 {
  margin: 0;
  font-family: var(--font-display);
  font-size: 20px;
  font-weight: 400;
  color: var(--paper-ink);
}
.lead {
  margin: var(--space-sm) 0 0;
  color: var(--paper-ink-2);
}
code {
  font-family: var(--font-mono);
  font-size: 0.88em;
  padding: 2px 6px;
  border-radius: var(--radius-sm);
  background: var(--paper-card);
  color: var(--paper-ink);
}
.badge {
  display: inline-flex;
  align-items: center;
  gap: var(--space-sm);
  padding: 6px 12px;
  border-radius: var(--radius-pill);
  background: var(--persona-teal-tint);
  color: var(--persona-teal);
  font-size: var(--type-small);
  font-weight: 600;
}
.badge-dot {
  width: 8px;
  height: 8px;
  border-radius: var(--radius-pill);
  background: var(--signal-crema);
}
.grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-md);
}
.card {
  background: var(--paper-raised);
  border: 1px solid var(--paper-rule);
  border-radius: var(--radius-lg);
  padding: var(--space-lg);
}
.metric {
  margin: var(--space-xs) 0 0;
  font-family: var(--font-display);
  font-size: 26px;
  line-height: 1.15;
  color: var(--paper-ink);
}
.sub {
  margin: var(--space-xs) 0 0;
  font-size: var(--type-small);
  color: var(--paper-ink-3);
}
.panel { display: flex; flex-direction: column; gap: var(--space-md); }
.panel-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-sm); }
.pill-tag {
  padding: 4px 10px;
  border-radius: var(--radius-pill);
  background: var(--persona-rust-tint);
  color: var(--persona-rust);
  font-size: var(--type-caption);
  font-weight: 600;
}
.actions { display: flex; flex-wrap: wrap; gap: var(--space-sm); }
.btn {
  min-height: 44px;
  padding: 0 var(--space-lg);
  border-radius: var(--radius-pill);
  border: 1px solid transparent;
  font: 600 var(--type-body)/1 var(--font-body);
  cursor: pointer;
}
.btn.primary {
  background: var(--latte-espresso);
  color: var(--latte-espresso-ink);
}
.btn.secondary {
  background: var(--latte-foam);
  color: var(--latte-foam-ink);
}
.btn.ghost {
  background: transparent;
  border-color: var(--paper-rule-strong);
  color: var(--paper-ink);
}
.btn:focus-visible, .note-link:focus-visible, .link-btn:focus-visible {
  outline: 2px solid var(--signal-crema);
  outline-offset: 2px;
}
.links {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-md);
  padding-top: var(--space-sm);
  border-top: 1px solid var(--paper-rule);
}
.note-link, .link-btn {
  color: var(--paper-ink-2);
  font: 600 var(--type-small)/1.4 var(--font-body);
  text-decoration: underline;
  text-underline-offset: 3px;
  background: none;
  border: 0;
  padding: 6px 0;
  cursor: pointer;
}
`

const THROWAWAY_JS = `window.__mountId = Math.random().toString(36).slice(2)
window.__themeEvents = []

function paintMeta(t) {
  document.getElementById('theme-label').textContent = t.look + ' · ' + t.mode
  document.getElementById('frame-label').textContent = t.frame
  document.getElementById('changes-label').textContent = window.__themeEvents.length + ' live switch' + (window.__themeEvents.length === 1 ? '' : 'es')
  document.getElementById('meta-line').textContent = t.framed ? 'Field Notes · in Apps' : 'Field Notes · direct'
}

paintMeta(loam.theme)
loam.onTheme((next) => {
  window.__themeEvents.push(next)
  paintMeta(next)
})

document.getElementById('file-anchor').href = loam.href({ file: 'Notes/plan.md', heading: 'Next steps' })
document.getElementById('thread-anchor').href = loam.href({ thread: 'a-quieter-week' })

document.getElementById('open-file').addEventListener('click', (e) => {
  loam.open({ file: 'Notes/plan.md', heading: 'Next steps' }, e)
})
document.getElementById('open-thread').addEventListener('click', (e) => {
  loam.open({ thread: 'a-quieter-week' }, e)
})
document.getElementById('open-settings').addEventListener('click', (e) => {
  loam.open({ settings: 'appearance' }, e)
})
document.getElementById('start-draft').addEventListener('click', () => {
  loam.draft({ agent: 'sprout', text: 'Let us walk through the field notes.' })
})
document.getElementById('open-missing').addEventListener('click', (e) => {
  loam.open({ file: 'Notes/does-not-exist.md' }, e)
})
`

async function setupWorld({ look, mode }) {
  const app = await oneProductFixture()
  app.installed = new Map()
  await installListedTheme(app, 'foundry')
  app.routes['GET /v1/plugins'] = (_, res) => json(res, { plugins: [...app.installed.values()] })

  const host = filesHost()
  for (const [k, handler] of Object.entries(host.routes)) {
    if (k.includes('/v1/files/')) app.routes[k] = handler
  }

  const appearance = {
    phone: { theme: look, mode, size: 100, options: {} },
    desktop: { theme: look, mode, size: 100, options: {} },
  }
  app.routes['GET /v1/settings/appearance'] = (_, res) => json(res, appearance)
  app.routes['PATCH /v1/settings/appearance'] = (req, res, url, raw) => {
    const patch = JSON.parse(raw || '{}')
    for (const kind of ['phone', 'desktop']) {
      if (patch[kind]) Object.assign(appearance[kind], patch[kind])
    }
    json(res, appearance)
  }

  const pluginRow = {
    name: 'Field Notes',
    url: APP_ROOT,
    also_at: [],
    source: 'yours',
    kind: 'plugin',
    owner: 'sprout',
    project: null,
    access: 'private',
    expires: null,
    shared_until: null,
    serves: 'plugin',
    frame: true,
    created: '2026-12-12T16:00:00Z',
    icon: null,
    plugin: 'field-notes',
    on: true,
    state: 'running',
  }
  app.routes['GET /v1/apps'] = (_, res) => json(res, { apps: [pluginRow], sources: ['yours'] })
  app.routes['POST /v1/apps/open'] = (_, res) => json(res, { recorded: true })

  return { app, appearance }
}

async function mountThrowawayApp(context) {
  await context.route('**/x/field-notes/**', (route) => {
    const pathname = new URL(route.request().url()).pathname
    if (pathname === '/x/field-notes/' || pathname === '/x/field-notes/index.html') {
      return route.fulfill({
        status: 200,
        headers: { 'content-type': 'text/html; charset=utf-8', 'content-security-policy': STRICT_CSP },
        body: THROWAWAY_HTML,
      })
    }
    if (pathname === '/x/field-notes/app.css') {
      return route.fulfill({
        status: 200,
        headers: { 'content-type': 'text/css; charset=utf-8', 'content-security-policy': STRICT_CSP },
        body: THROWAWAY_CSS,
      })
    }
    if (pathname === '/x/field-notes/app.js') {
      return route.fulfill({
        status: 200,
        headers: { 'content-type': 'text/javascript; charset=utf-8', 'content-security-policy': STRICT_CSP },
        body: THROWAWAY_JS,
      })
    }
    return route.fulfill({ status: 404, body: 'not found' })
  })
}

async function settle(page, frame = null) {
  await page.evaluate(async () => {
    await document.fonts.ready
    await new Promise(requestAnimationFrame)
    await new Promise(requestAnimationFrame)
  })
  if (frame) {
    await frame.evaluate(async () => {
      await document.fonts.ready
      await new Promise(requestAnimationFrame)
      await new Promise(requestAnimationFrame)
    })
  }
  await page.waitForTimeout(80)
}

async function clickInFrame(page, frame, selector) {
  await frame.locator(selector).waitFor()
  const pt = await page.evaluate((sel) => {
    const iframe = document.querySelector('iframe.apps-embed')
    const fRect = iframe.getBoundingClientRect()
    const scale = parseFloat(getComputedStyle(document.body).zoom) || 1
    const el = iframe.contentDocument.querySelector(sel)
    el.scrollIntoView({ block: 'center', inline: 'center' })
    const r = el.getBoundingClientRect()
    return {
      x: fRect.left + (r.left + r.width / 2) * scale,
      y: fRect.top + (r.top + r.height / 2) * scale,
    }
  }, selector)
  await page.mouse.click(pt.x, pt.y)
}

const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

const summary = []
try {
  // 1. Matrix captures + live theme switch verification across phone & desktop, light & dark, Latte & Foundry.
  for (const width of [390, 1440]) {
    const wide = width === 1440
    for (const look of ['latte', 'foundry']) {
      for (const mode of ['light', 'dark']) {
        const { app } = await setupWorld({ look, mode })
        const context = await browser.newContext({
          viewport: { width, height: wide ? 900 : 844 },
          colorScheme: mode,
          hasTouch: !wide,
          isMobile: !wide,
          reducedMotion: 'reduce',
          serviceWorkers: 'block',
        })
        const errors = []
        try {
          await mountThrowawayApp(context)
          const page = await context.newPage()
          page.setDefaultTimeout(12000)
          page.on('pageerror', (err) => errors.push(`pageerror: ${err.message}`))
          page.on('console', (msg) => {
            if (msg.type() === 'error' && /content security policy|refused to/i.test(msg.text())) {
              errors.push(`csp: ${msg.text()}`)
            }
          })
          page.on('response', (res) => {
            const u = res.url()
            if (res.status() >= 400 && /\/(?:loam-app\.|theme-fonts\/|themes\.css|x\/field-notes\/)/.test(u)) {
              errors.push(`http ${res.status()}: ${u}`)
            }
          })

          await page.goto(`${app.url}/apps?url=${encodeURIComponent(APP_ROOT)}`)
          const frameEl = page.locator('iframe.apps-embed')
          await frameEl.waitFor()
          const frame = await frameEl.elementHandle().then((h) => h.contentFrame())
          await frame.locator('#theme-label').waitFor()
          await settle(page, frame)

          const metrics = await frame.evaluate(() => {
            const root = document.documentElement
            const cs = getComputedStyle(root)
            const bodyCs = getComputedStyle(document.body)
            const h1Cs = getComputedStyle(document.querySelector('h1'))
            return {
              look: root.dataset.look,
              theme: root.dataset.theme,
              framedAttr: root.hasAttribute('data-loam-framed'),
              frameKind: root.dataset.loamFrame,
              colorScheme: cs.colorScheme,
              paperPage: cs.getPropertyValue('--paper-page').trim(),
              readingGround: cs.getPropertyValue('--reading-ground').trim(),
              radiusPill: cs.getPropertyValue('--radius-pill').trim(),
              fontDisplay: cs.getPropertyValue('--font-display').trim(),
              safeTop: cs.getPropertyValue('--loam-safe-top').trim(),
              bodyBg: bodyCs.backgroundColor,
              h1Font: h1Cs.fontFamily,
              loamFramed: globalThis.loam.framed,
              loamTheme: globalThis.loam.theme,
              fileHref: globalThis.loam.href({ file: 'Notes/plan.md', heading: 'Next steps' }),
              threadHref: globalThis.loam.href({ thread: 'a-quieter-week' }),
              overflow: document.documentElement.scrollWidth > window.innerWidth,
            }
          })

          assert.equal(metrics.look, look)
          assert.equal(metrics.theme, mode)
          assert.equal(metrics.framedAttr, true)
          assert.equal(metrics.loamFramed, true)
          assert.equal(metrics.frameKind, wide ? 'pane' : 'phone')
          assert.equal(metrics.colorScheme, mode)
          assert.equal(metrics.safeTop, '0px')
          assert.equal(metrics.fileHref, '/files/vault/Notes/plan.md#Next%20steps')
          assert.equal(metrics.threadHref, '/threads/a-quieter-week')
          assert.equal(metrics.overflow, false, `horizontal overflow at ${width} ${look} ${mode}`)
          if (look === 'foundry') {
            assert.equal(metrics.radiusPill, '8px')
            assert.match(metrics.fontDisplay, /Big Shoulders Display/)
          } else {
            assert.equal(metrics.radiusPill, '999px')
            assert.match(metrics.fontDisplay, /Caprasimo/)
          }

          if (out) {
            await page.screenshot({
              path: path.join(out, `apps-${look}-${width}-${mode}.png`),
              animations: 'disabled',
            })
          }

          assert.deepEqual(errors, [])
          summary.push({ scene: 'apps-theme', width, look, mode, radiusPill: metrics.radiusPill, fontDisplay: metrics.fontDisplay })
          console.log(`PASS apps ${look} ${width} ${mode}`)
        } finally {
          await context.close()
          await app.close()
        }
      }
    }
  }

  // 2. Live theme switch while open + open file / open thread / declarative <a> / settings / draft (framed)
  for (const width of [390, 1440]) {
    const wide = width === 1440
    const { app } = await setupWorld({ look: 'latte', mode: 'light' })
    const context = await browser.newContext({
      viewport: { width, height: wide ? 900 : 844 },
      colorScheme: 'light',
      hasTouch: !wide,
      isMobile: !wide,
      reducedMotion: 'reduce',
      serviceWorkers: 'block',
    })
    const errors = []
    try {
      await mountThrowawayApp(context)
      const page = await context.newPage()
      page.setDefaultTimeout(12000)
      page.on('pageerror', (err) => errors.push(`pageerror: ${err.message}`))
      page.on('console', (msg) => {
        if (msg.type() === 'error' && /content security policy|refused to/i.test(msg.text())) {
          errors.push(`csp: ${msg.text()}`)
        }
      })
      page.on('response', (res) => {
        const u = res.url()
        if (res.status() >= 400 && /\/(?:loam-app\.|theme-fonts\/|themes\.css|x\/field-notes\/)/.test(u)) {
          errors.push(`http ${res.status()}: ${u}`)
        }
      })

      await page.goto(`${app.url}/apps?url=${encodeURIComponent(APP_ROOT)}`)
      const frameEl = page.locator('iframe.apps-embed')
      await frameEl.waitFor()
      const frame = await frameEl.elementHandle().then((h) => h.contentFrame())
      await frame.locator('#open-file').waitFor()
      await settle(page, frame)
      const initialMountId = await frame.evaluate(() => window.__mountId)

      // 2a. Open Settings › Appearance via loam.open({ settings: 'appearance' }) and switch live to Foundry + Dark.
      await clickInFrame(page, frame, '#open-settings')
      await page.locator('.sheet.settings').waitFor()
      await page.getByRole('button', { name: 'Dark', exact: true }).click()
      await page.locator('.theme-choice', { hasText: 'Foundry' }).first().click()
      await page.keyboard.press('Escape')
      await page.locator('.sheet.settings').waitFor({ state: 'hidden' })
      await settle(page, frame)

      const switched = await frame.evaluate(() => {
        const cs = getComputedStyle(document.documentElement)
        return {
          mountId: window.__mountId,
          look: document.documentElement.dataset.look,
          mode: document.documentElement.dataset.theme,
          radiusPill: cs.getPropertyValue('--radius-pill').trim(),
          fontDisplay: cs.getPropertyValue('--font-display').trim(),
          events: window.__themeEvents.length,
          lastEvent: window.__themeEvents.at(-1),
        }
      })
      assert.equal(switched.mountId, initialMountId, 'iframe must not reload on live theme switch')
      assert.equal(switched.look, 'foundry')
      assert.equal(switched.mode, 'dark')
      assert.equal(switched.radiusPill, '8px')
      assert.match(switched.fontDisplay, /Big Shoulders Display/)
      assert.ok(switched.events >= 1, 'loam.onTheme must fire on live theme switch')
      assert.equal(switched.lastEvent.look, 'foundry')
      assert.equal(switched.lastEvent.mode, 'dark')

      // Switch back to Latte light for clear open-verb captures.
      await clickInFrame(page, frame, '#open-settings')
      await page.locator('.sheet.settings').waitFor()
      await page.getByRole('button', { name: 'Light', exact: true }).click()
      await page.locator('.theme-choice', { hasText: 'Latte' }).first().click()
      await page.keyboard.press('Escape')
      await page.locator('.sheet.settings').waitFor({ state: 'hidden' })
      await settle(page, frame)

      // 2b. loam.open({ file: 'Notes/plan.md', heading: 'Next steps' })
      await clickInFrame(page, frame, '#open-file')
      const fileScope = wide ? page.locator('[data-panel=side]') : page.locator('.screen.files')
      await fileScope.getByText('The plan').waitFor()
      await settle(page)
      if (wide) {
        // App stays alive in main pane beside the side panel!
        assert.equal(await frame.evaluate(() => window.__mountId), initialMountId)
      } else {
        assert.equal(new URL(page.url()).pathname, '/files/vault/Notes/plan.md')
      }
      if (out) {
        await page.screenshot({ path: path.join(out, `framed-open-file-${width}.png`), animations: 'disabled' })
      }
      if (!wide) {
        await page.locator('.screen.files .panel-history-back').click()
        await page.locator('iframe.apps-embed').waitFor()
        await settle(page)
      }

      // 2c. loam.open({ thread: 'a-quieter-week' })
      const frame2 = await page.locator('iframe.apps-embed').elementHandle().then((h) => h.contentFrame())
      await clickInFrame(page, frame2, '#open-thread')
      const threadScope = wide ? page.locator('[data-panel=side]') : page.locator('.tt-conversation')
      await threadScope.locator('[data-message-id]').first().waitFor()
      await settle(page)
      if (wide) {
        assert.equal(await frame2.evaluate(() => window.__mountId), initialMountId)
      } else {
        assert.equal(new URL(page.url()).pathname, '/threads/a-quieter-week')
      }
      if (out) {
        await page.screenshot({ path: path.join(out, `framed-open-thread-${width}.png`), animations: 'disabled' })
      }
      if (!wide) {
        await page.locator('.tt-head .panel-history-back').click()
        await page.locator('iframe.apps-embed').waitFor()
        await settle(page)
      }

      // 2d. Declarative <a href="${loam.href({ file })}"> click inside iframe (intercepted cleanly, no frame-ancestors error).
      const frame3 = await page.locator('iframe.apps-embed').elementHandle().then((h) => h.contentFrame())
      await clickInFrame(page, frame3, '#file-anchor')
      await (wide ? page.locator('[data-panel=side]') : page.locator('.screen.files')).getByText('The plan').waitFor()
      if (!wide) {
        await page.locator('.screen.files .panel-history-back').click()
        await page.locator('iframe.apps-embed').waitFor()
      }

      // 2e. Missing file opens calm Files 404 screen (not a broken folder).
      const frame4 = await page.locator('iframe.apps-embed').elementHandle().then((h) => h.contentFrame())
      await clickInFrame(page, frame4, '#open-missing')
      await (wide ? page.locator('[data-panel=side]') : page.locator('.screen.files')).locator('.fs-notfound').waitFor()
      if (!wide) {
        await page.locator('.screen.files .panel-history-back').click()
        await page.locator('iframe.apps-embed').waitFor()
      }

      // 2f. loam.draft({ agent: 'sprout', text }) opens an unsent draft in Chats.
      const frame5 = await page.locator('iframe.apps-embed').elementHandle().then((h) => h.contentFrame())
      await clickInFrame(page, frame5, '#start-draft')
      const composer = page.locator('[contenteditable="true"]').first()
      await composer.waitFor()
      assert.equal((await composer.innerText()).trim(), 'Let us walk through the field notes.')

      assert.deepEqual(errors, [])
      summary.push({ scene: 'framed-verbs-and-live-switch', width, ok: true })
      console.log(`PASS framed live-switch + open verbs (${width})`)
    } finally {
      await context.close()
      await app.close()
    }
  }

  // 3. Standalone direct open (/x/field-notes/) at phone & desktop: theme, live focus refresh, open file, open thread, draft.
  for (const width of [390, 1440]) {
    const wide = width === 1440
    const { app, appearance } = await setupWorld({ look: 'latte', mode: 'light' })
    const context = await browser.newContext({
      viewport: { width, height: wide ? 900 : 844 },
      colorScheme: 'light',
      hasTouch: !wide,
      isMobile: !wide,
      reducedMotion: 'reduce',
      serviceWorkers: 'block',
    })
    const errors = []
    try {
      await mountThrowawayApp(context)
      const page = await context.newPage()
      page.setDefaultTimeout(12000)
      page.on('pageerror', (err) => errors.push(`pageerror: ${err.message}`))
      page.on('console', (msg) => {
        if (msg.type() === 'error' && /content security policy|refused to/i.test(msg.text())) {
          errors.push(`csp: ${msg.text()}`)
        }
      })
      page.on('response', (res) => {
        const u = res.url()
        if (res.status() >= 400 && /\/(?:loam-app\.|theme-fonts\/|themes\.css|x\/field-notes\/)/.test(u)) {
          errors.push(`http ${res.status()}: ${u}`)
        }
      })

      await page.goto(`${app.url}${APP_ROOT}`)
      await page.locator('#open-file').waitFor()
      await settle(page)

      const direct = await page.evaluate(() => ({
        framed: globalThis.loam.framed,
        frame: document.documentElement.dataset.loamFrame,
        look: document.documentElement.dataset.look,
        mode: document.documentElement.dataset.theme,
        themeColor: document.querySelector('meta[name="theme-color"]')?.content || '',
      }))
      assert.equal(direct.framed, false)
      assert.equal(direct.frame, 'standalone')
      assert.equal(direct.look, 'latte')
      assert.equal(direct.mode, 'light')
      assert.ok(direct.themeColor, 'standalone page sets meta[name="theme-color"]')

      // Simulate owner changing appearance in another tab and returning focus to standalone app.
      appearance.phone.theme = 'foundry'
      appearance.phone.mode = 'dark'
      appearance.desktop.theme = 'foundry'
      appearance.desktop.mode = 'dark'
      await page.evaluate(() => window.dispatchEvent(new Event('focus')))
      await page.waitForFunction(() => document.documentElement.dataset.look === 'foundry' && document.documentElement.dataset.theme === 'dark')

      // Open file directly -> top-level navigation to /files/vault/Notes/plan.md
      await page.locator('#open-file').click()
      await page.waitForURL('**/files/vault/Notes/plan.md#Next%20steps')
      await page.getByText('The plan').waitFor()

      // Return to standalone app -> Open thread directly -> /threads/a-quieter-week
      await page.goto(`${app.url}${APP_ROOT}`)
      await page.locator('#open-thread').waitFor()
      await page.locator('#open-thread').click()
      await page.waitForURL('**/threads/a-quieter-week')
      await page.locator('.tt-stream').waitFor()

      // Return to standalone app -> Draft directly -> / with unsent pre-filled draft
      await page.goto(`${app.url}${APP_ROOT}`)
      await page.locator('#start-draft').waitFor()
      await page.locator('#start-draft').click()
      await page.waitForURL((u) => u.pathname === '/')
      const composer = page.locator('[contenteditable="true"]').first()
      await composer.waitFor()
      assert.equal((await composer.innerText()).trim(), 'Let us walk through the field notes.')

      assert.deepEqual(errors, [])
      summary.push({ scene: 'standalone-verbs-and-focus-refresh', width, ok: true })
      console.log(`PASS standalone open verbs + focus refresh (${width})`)
    } finally {
      await context.close()
      await app.close()
    }
  }

  if (out) await writeFile(path.join(out, 'report.json'), JSON.stringify(summary, null, 2) + '\n')
  console.log('ALL app-page browser checks passed')
} finally {
  await browser.close()
}
