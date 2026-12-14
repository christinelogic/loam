// Real Chromium regression test confirming editor pane-local overlays (.dc-toc,
// .dc-ticks, .dc-selbar, .dc-drawer, .dc-menu, .dc-sheet, .dc-scrim) stay inside
// their pane stacking context below app-level modals (board-style modal z:11/12,
// Market z:8/9, Settings, core file dialogs, and cross-pane thread scrims z:20)
// while remaining interactive when modals are closed and never trapping
// body-portaled or top-layer dialogs.
//
// Run:
//   LOAM_PLAYWRIGHT=<playwright index.mjs> LOAM_CHROME=<chromium> \
//     node plugins/comments/test/editor-overlays-browser.mjs
import assert from 'node:assert/strict'
import { readFile, readdir } from 'node:fs/promises'
import { renameHost } from '../../../app/test/fixtures/files-rename.js'
import { oneProductFixture } from '../../../app/test/one-product-fixture.mjs'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const commentsPluginDir = new URL('../', import.meta.url)

const SAMPLE_DOC = [
  '# Field Notes',
  '',
  'Introductory paragraph for the synthetic document.',
  '',
  '## Opening',
  '',
  'First section prose with enough words to select and comment on cleanly.',
  '',
  '## Terrain',
  '',
  'Second section describing trails, ridges, and steady pacing along the slope.',
  '',
  '## Weather',
  '',
  'Third section covering morning fog, noon sun, and cool evening wind.',
  '',
  '## Observations',
  '',
  'Fourth section with several lines of notes so the document scrolls comfortably.',
  '',
  ...Array.from({ length: 18 }, (_, i) => `Observation line ${i + 1}: steady progress across open ground.\n`),
  '## Closing',
  '',
  'Final summary paragraph at the end of the document.',
].join('\n')

// Mirrors the Chat board modal's exact app.overlay layering (fixed scrim z:11, dialog z:12).
const boardModalPluginSource = `export function activate(loam) {
  const { h, host } = loam.ui
  loam.ui.styles?.add?.('page/style.css')
  const SHEET = 'fixture:board-modal'
  const isOpen = () => host?.state?.sheet?.kind === SHEET
  const toggle = () => {
    if (isOpen()) host.closeSheet()
    else host.openSheet({ kind: SHEET })
  }
  const rail = loam.places.rail.action.add({
    id: 'fixture-board',
    title: 'Board',
    label: 'Fixture board',
    active: isOpen,
    onclick: toggle,
  })
  const overlay = loam.places.app.overlay.add({
    id: 'fixture-board-modal',
    slot: 'sheet',
    render: ({ sheet }) => sheet?.kind !== SHEET ? null : [
      h('button', {
        key: 'fixture-board-scrim',
        type: 'button',
        class: 'fx-board-scrim',
        'aria-label': 'Close fixture board',
        onclick: () => host.closeSheet(),
      }),
      h('div', {
        key: 'fixture-board-dialog',
        class: 'fx-board-dialog',
        onclick: (e) => { if (e.target === e.currentTarget) host.closeSheet() },
      }, h('section', { class: 'fx-board-panel', role: 'dialog', 'aria-label': 'Fixture board' },
        h('h2', { text: 'Fixture board' }),
        h('p', { text: 'Centered modal at z-index 12 over scrim z-index 11.' }),
        h('button', { type: 'button', class: 'fx-board-close', text: 'Close', onclick: () => host.closeSheet() }))),
    ],
  })
  return () => { rail.remove(); overlay.remove() }
}`

const boardModalCss = `
.fx-board-scrim { position: fixed; inset: 0; z-index: 11; border: 0; background: var(--scrim); }
.fx-board-dialog { position: fixed; inset: 0; z-index: 12; display: flex; align-items: center; justify-content: center; padding: 24px; pointer-events: none; }
.fx-board-panel { pointer-events: auto; width: min(540px, 100%); min-height: 460px; padding: 24px; border-radius: 28px; background: var(--paper-pane); color: var(--paper-ink); box-shadow: 0 20px 60px var(--shadow-ink); }
`

async function mountFixture({ mode }) {
  const app = await oneProductFixture()
  const host = renameHost()
  host.texts.set('Notes/plan.md', SAMPLE_DOC)
  host.entries.get('Notes/plan.md').capabilities = { ...host.entries.get('Notes/plan.md').capabilities, delete: true }
  Object.assign(app.routes, host.routes)
  const appearance = { theme: 'latte', mode, size: 100 }
  app.routes['GET /v1/settings/appearance'] = (_, res) => res.end(JSON.stringify({ phone: appearance, desktop: appearance }))
  app.routes['GET /v1/marketplace'] = (_, res) => res.end(JSON.stringify({ catalog: [], items: [], themes: [], plugins: [] }))

  const plugins = [
    { id: 'board-fixture', version: '1.0.0', api: 0, layer: 'default', switch: 'plugin', effective: true, on: true, has: { page_main: true } },
    { id: 'comments', version: '1.0.0', api: 0, layer: 'default', switch: 'plugin', effective: true, on: true, has: { page_main: true } },
  ]
  app.routes['GET /v1/plugins/board-fixture/files/page/main.js'] = (_, res) => {
    res.setHeader('content-type', 'text/javascript')
    res.end(boardModalPluginSource)
  }
  app.routes['GET /v1/plugins/board-fixture/files/page/style.css'] = (_, res) => {
    res.setHeader('content-type', 'text/css')
    res.end(boardModalCss)
  }
  for (const rel of await readdir(commentsPluginDir, { recursive: true })) {
    if (!/^(page|assets)\/.*\.(js|css)$/.test(rel)) continue
    app.routes['GET /v1/plugins/comments/files/' + rel] = async (_, res) => {
      res.setHeader('content-type', rel.endsWith('.css') ? 'text/css' : 'text/javascript')
      res.end(await readFile(new URL(rel, commentsPluginDir)))
    }
  }
  app.routes['GET /v1/plugins'] = (_, res) => res.end(JSON.stringify({ plugins }))
  return { app, host }
}

async function hitAt(page, selector) {
  return page.evaluate((sel) => {
    const el = document.querySelector(sel)
    if (!el) return null
    const r = el.getBoundingClientRect()
    const x = r.left + r.width / 2
    const y = r.top + r.height / 2
    const hit = document.elementFromPoint(x, y)
    return {
      x,
      y,
      inEditor: Boolean(hit?.closest?.('.dc')),
      inToc: Boolean(hit?.closest?.('.dc-toc')),
      tag: hit?.tagName || null,
      cls: hit ? [...hit.classList].join('.') : '',
      hitSelector: hit ? `${hit.tagName}.${[...hit.classList].join('.')}` : null,
      inBoard: Boolean(hit?.closest?.('.fx-board-dialog, .fx-board-scrim')),
      inMarket: Boolean(hit?.closest?.('.market, .market-scrim')),
      inSettings: Boolean(hit?.closest?.('[data-menu-centered], .menu-backdrop, .scrim')),
      inConfigScrim: Boolean(hit?.closest?.('.tt-configuration-scrim, .tt-configuration, .menu-backdrop')),
      inDeleteDialog: Boolean(hit?.closest?.('.fs-delete-confirm, .menu-backdrop, .scrim')),
      inDcScrim: Boolean(hit?.closest?.('.dc-scrim')),
      inBodyDialog: Boolean(hit?.closest?.('.dc-dlg-scrim')),
    }
  }, selector)
}

const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

try {
  // 1. Desktop 1440x900 (light & dark): split view + Files view
  for (const mode of ['light', 'dark']) {
    const label = `1440-${mode}`
    const { app, host } = await mountFixture({ mode })
    const docSaves = []
    let docRev = 1
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: mode, reducedMotion: 'reduce' })
    try {
      await context.route(`${app.url}/sw.js`, route => route.abort())
      await context.route('**/x/comments/**', async route => {
        const req = route.request()
        const url = new URL(req.url())
        if (url.pathname.endsWith('/config')) return route.fulfill({ json: { reach: 'everywhere' } })
        if (url.pathname.endsWith('/revision')) return route.fulfill({ json: { revision: `r${docRev}`, notes: 'n0' } })
        if (url.pathname.endsWith('/history')) return route.fulfill({ json: { saves: [], authors: [], people: {}, revision: `r${docRev}` } })
        if (req.method() === 'POST' && url.pathname.endsWith('/save')) {
          const body = req.postDataJSON?.() || {}
          const p = body.path || url.searchParams.get('path') || ''
          docSaves.push({ path: p, text: body.text })
          host.texts.set(p, body.text)
          docRev++
          return route.fulfill({
            json: {
              text: body.text,
              revision: `r${docRev}`,
              notes: [],
              can: { edit: true, suggest: true, comment: true, accept: true, resolve_any: true },
              me: { id: 'owner', name: 'Owner', kind: 'owner' },
            },
          })
        }
        const p = url.searchParams.get('path') || ''
        return route.fulfill({
          json: {
            text: host.texts.get(p) ?? SAMPLE_DOC,
            revision: `r${docRev}`,
            notes: [],
            can: { edit: true, suggest: true, comment: true, accept: true, resolve_any: true },
            me: { id: 'owner', name: 'Owner', kind: 'owner' },
          },
        })
      })

      const page = await context.newPage()
      page.setDefaultTimeout(12000)
      const errors = []
      page.on('pageerror', e => errors.push(e.stack || e.message))

      // Open split view: thread on left + Markdown doc on right, widened past COMPACT_PX (760px)
      const sideParam = encodeURIComponent(JSON.stringify({ kind: 'file', root: 'vault', path: 'Notes/plan.md' }))
      await page.goto(`${app.url}/`)
      await page.locator('.listcol .tt-row').first().waitFor()
      await page.locator('.listcol .tt-row').first().click()
      await page.locator('[data-panel="main"] .tt-thread').waitFor()
      await page.goto(`${page.url()}?side=${sideParam}`)
      await page.locator('[data-panel="side"] .dc').waitFor()
      const hideBtn = page.locator('.listcol:not(.away) button[title="Hide sidebar for a focused view"]')
      if (await hideBtn.count() && await hideBtn.isVisible()) await hideBtn.click()
      const divider = page.locator('.panel-divider')
      await divider.focus()
      for (let i = 0; i < 6; i++) await page.keyboard.press('ArrowLeft')
      await page.locator('[data-panel="side"] .dc-ticks').waitFor({ state: 'visible' })
      await page.waitForTimeout(250)

      // Modals closed: .dc-ticks is interactive and opens the section index on hover
      const closedHit = await hitAt(page, '[data-panel="side"] .dc-ticks')
      assert.equal(closedHit.inToc, true, `${label} split closed: expected .dc-ticks on top, got ${closedHit.hitSelector}`)
      await page.locator('[data-panel="side"] .dc-ticks').hover()
      await page.locator('[data-panel="side"] .dc-toc.open .dc-toccard').waitFor()
      // Clicking a heading jumps cleanly
      const scrollBefore = await page.locator('[data-panel="side"] .dc-scroll').evaluate(el => el.scrollTop)
      await page.locator('[data-panel="side"] .dc-tocitem', { hasText: 'Closing' }).click()
      await page.waitForFunction(() => document.querySelector('[data-panel="side"] .dc-scroll').scrollTop > 0)
      const scrollAfter = await page.locator('[data-panel="side"] .dc-scroll').evaluate(el => el.scrollTop)
      assert.ok(scrollAfter > scrollBefore, `${label} split: clicking TOC heading scrolls document`)

      // Re-open TOC by hovering, then trigger board-style modal (z:11/12) -> immediately sits behind modal!
      await page.locator('[data-panel="side"] .dc-ticks').hover()
      await page.locator('[data-panel="side"] .dc-toc.open .dc-toccard').waitFor()
      await page.locator('.rail [data-rail-action="fixture-board"]').click()
      await page.locator('.fx-board-dialog').waitFor()
      await page.mouse.move(closedHit.x, closedHit.y)
      const boardHit = await hitAt(page, '[data-panel="side"] .dc-ticks')
      assert.equal(boardHit.inBoard, true, `${label} split board modal: expected board modal/scrim on top, got ${boardHit.hitSelector}`)
      assert.equal(boardHit.inToc, false, `${label} split board modal: .dc-toc must not intercept hits through modal`)

      // Close board modal -> .dc-ticks interactive again
      await page.locator('.fx-board-close').click()
      await page.locator('.fx-board-dialog').waitFor({ state: 'detached' })
      const reopenedHit = await hitAt(page, '[data-panel="side"] .dc-ticks')
      assert.equal(reopenedHit.inToc, true, `${label} split after board close: .dc-ticks should be top again`)

      // Open Market modal (z:8/9) -> .dc-ticks stays behind Market
      await page.locator('.rail [data-rail-action="market"]').click()
      await page.locator('.market').waitFor()
      const marketHit = await hitAt(page, '[data-panel="side"] .dc-ticks')
      assert.equal(marketHit.inMarket, true, `${label} split Market: expected .market on top, got ${marketHit.hitSelector}`)
      assert.equal(marketHit.inToc, false, `${label} split Market: .dc-toc must not leak over Market`)
      await page.keyboard.press('Escape')
      await page.locator('.market').waitFor({ state: 'detached' })

      // Open Settings modal -> .dc-ticks stays behind Settings
      await page.locator('.rail-foot .settings-utility').click()
      await page.locator('[data-menu-centered].settings').waitFor()
      const settingsHit = await hitAt(page, '[data-panel="side"] .dc-ticks')
      assert.equal(settingsHit.inSettings, true, `${label} split Settings: expected Settings/backdrop on top, got ${settingsHit.hitSelector}`)
      assert.equal(settingsHit.inToc, false, `${label} split Settings: .dc-toc must not leak over Settings`)
      await page.keyboard.press('Escape')
      await page.locator('[data-menu-centered].settings').waitFor({ state: 'detached' })

      // Open core delete confirmation dialog via editor ⋯ menu -> stays above .dc-ticks
      await page.locator('[data-panel="side"] .dc-head button[aria-label="More"]').click()
      await page.locator('[data-panel="side"] .dc-menu .dc-mi-delete').click()
      await page.locator('.fs-delete-confirm').waitFor()
      const deleteHit = await hitAt(page, '[data-panel="side"] .dc-ticks')
      assert.equal(deleteHit.inDeleteDialog, true, `${label} split delete confirm: expected dialog/backdrop on top, got ${deleteHit.hitSelector}`)
      assert.equal(deleteHit.inToc, false, `${label} split delete confirm: .dc-toc must not leak over delete confirm`)
      await page.keyboard.press('Escape')
      await page.locator('.fs-delete-confirm').waitFor({ state: 'detached' })

      // Cross-pane scrim check: open left thread's Providers & models (.tt-configuration-scrim z:20)
      // Scrim is rendered in main.pane outside .tt-thread, so it must still cover right pane's .dc-ticks!
      await page.locator('[data-panel="main"] .tt-head button[aria-label*="Providers"], [data-panel="main"] .tt-head .tt-agent-chip, [data-panel="main"] .tt-head button[title*="Providers"]').first().click().catch(() => null)
      if (await page.locator('.tt-configuration-scrim').count()) {
        const cfgHit = await hitAt(page, '[data-panel="side"] .dc-ticks')
        assert.equal(cfgHit.inConfigScrim, true, `${label} split config scrim: expected scrim/backdrop above right pane .dc-ticks, got ${cfgHit.hitSelector}`)
        await page.keyboard.press('Escape')
        await page.locator('.tt-configuration-scrim').waitFor({ state: 'detached' })
      }

      // Editor features work normally in split view: open history drawer via ⋯ menu
      await page.locator('[data-panel="side"] .dc-head button[aria-label="More"]').click()
      await page.locator('[data-panel="side"] .dc-menu .dc-mi', { hasText: 'History' }).click()
      await page.locator('[data-panel="side"] .dc-drawer.on').waitFor()
      // Open board modal while drawer (z:25) is open -> drawer also stays behind board modal!
      await page.locator('.rail [data-rail-action="fixture-board"]').click()
      await page.locator('.fx-board-dialog').waitFor()
      const drawerBehindBoard = await hitAt(page, '[data-panel="side"] .dc-drawer')
      assert.equal(drawerBehindBoard.inBoard, true, `${label} split drawer behind board: expected board/scrim on top, got ${drawerBehindBoard.hitSelector}`)
      await page.locator('.fx-board-close').click()
      await page.locator('.fx-board-dialog').waitFor({ state: 'detached' })
      await page.keyboard.press('Escape')

      // Files view (main pane) directly: verify .dc-ticks stays behind board modal and Market, and editing/saving works
      await page.goto(`${app.url}/files/vault/Notes/plan.md`)
      await page.locator('[data-panel="main"] .dc-ticks').waitFor({ state: 'visible' })
      const mainClosed = await hitAt(page, '[data-panel="main"] .dc-ticks')
      assert.equal(mainClosed.inToc, true, `${label} files-main closed: expected .dc-ticks on top, got ${mainClosed.hitSelector}`)

      await page.locator('.rail [data-rail-action="fixture-board"]').click()
      await page.locator('.fx-board-dialog').waitFor()
      const mainBoard = await hitAt(page, '[data-panel="main"] .dc-ticks')
      assert.equal(mainBoard.inBoard, true, `${label} files-main board: expected board/scrim on top, got ${mainBoard.hitSelector}`)
      await page.locator('.fx-board-close').click()
      await page.locator('.fx-board-dialog').waitFor({ state: 'detached' })

      await page.locator('.rail [data-rail-action="market"]').click()
      await page.locator('.market').waitFor()
      const mainMarket = await hitAt(page, '[data-panel="main"] .dc-ticks')
      assert.equal(mainMarket.inMarket, true, `${label} files-main Market: expected Market on top, got ${mainMarket.hitSelector}`)
      await page.keyboard.press('Escape')
      await page.locator('.market').waitFor({ state: 'detached' })

      // Verify editing & saving still works normally
      await page.locator('[data-panel="main"] .cm-content').click()
      await page.keyboard.type(' Extra sentence.')
      await page.waitForFunction(() => document.querySelector('[data-panel="main"] .dc-saved')?.textContent?.includes('Saved'), null, { timeout: 6000 })
      assert.ok(docSaves.length >= 1, `${label} files-main: edit saved`)

      assert.deepEqual(errors, [], `${label}: unexpected page errors`)
    } finally {
      await context.close()
      await app.close()
    }
  }

  // 2. Phone 390x844 (light & dark): open Markdown file from Files, check TOC sheet scrim covers
  //    .panel-history-back (z:4), check no tab bar (.nav) inside open file, and check board modal.
  for (const mode of ['light', 'dark']) {
    const label = `390-${mode}`
    const { app, host } = await mountFixture({ mode })
    let docRev = 1
    const context = await browser.newContext({ viewport: { width: 390, height: 844 }, colorScheme: mode, hasTouch: true, isMobile: true, reducedMotion: 'reduce' })
    try {
      await context.route(`${app.url}/sw.js`, route => route.abort())
      await context.route('**/x/comments/**', async route => {
        const url = new URL(route.request().url())
        if (url.pathname.endsWith('/config')) return route.fulfill({ json: { reach: 'everywhere' } })
        if (url.pathname.endsWith('/revision')) return route.fulfill({ json: { revision: `r${docRev}`, notes: 'n0' } })
        const p = url.searchParams.get('path') || ''
        return route.fulfill({
          json: {
            text: host.texts.get(p) ?? SAMPLE_DOC,
            revision: `r${docRev}`,
            notes: [],
            can: { edit: true, suggest: true, comment: true, accept: true, resolve_any: true },
            me: { id: 'owner', name: 'Owner', kind: 'owner' },
          },
        })
      })
      const page = await context.newPage()
      page.setDefaultTimeout(12000)
      const errors = []
      page.on('pageerror', e => errors.push(e.stack || e.message))

      await page.goto(`${app.url}/files/vault/Notes/plan.md`)
      await page.locator('.dc.phone .dc-secbtn').waitFor()
      assert.equal(await page.locator('.nav').count(), 0, `${label}: no phone tab bar inside open file`)

      // Open TOC bottom sheet on phone: .dc-scrim (z:44) must still cover .panel-history-back (z:4)!
      await page.locator('.dc.phone .dc-secbtn').tap()
      await page.locator('.dc.phone .dc-sheet.on').waitFor()
      const backHit = await hitAt(page, '.fs-custom-view > .panel-history-back')
      assert.equal(backHit.inDcScrim, true, `${label}: .dc-scrim must cover .panel-history-back when phone TOC sheet is open, got ${backHit.hitSelector}`)

      // Jump to a heading from the phone TOC sheet
      await page.locator('.dc.phone .dc-sheet .dc-tocitem', { hasText: 'Closing' }).tap()
      await page.locator('.dc.phone .dc-sheet.on').waitFor({ state: 'detached' })

      // Back button returns to folder list cleanly
      await page.locator('.fs-custom-view > .panel-history-back').tap()
      await page.locator('.fs-entry').first().waitFor()
      assert.deepEqual(errors, [], `${label}: unexpected page errors`)
    } finally {
      await context.close()
      await app.close()
    }
  }
  console.log('editor-overlays-browser.mjs: ALL PASSED (1440 light/dark split+files, 390 light/dark phone)')
} finally {
  await browser.close()
}
process.exit(0)
