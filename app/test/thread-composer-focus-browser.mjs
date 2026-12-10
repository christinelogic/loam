// Composer focus across thread creation and desktop/mobile thread opening.
import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { oneProductFixture } from './one-product-fixture.mjs'

const out = process.env.THREAD_COMPOSER_FOCUS_EVIDENCE
if (!out) throw new Error('Set THREAD_COMPOSER_FOCUS_EVIDENCE')
await mkdir(out, { recursive: true })
const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const source = await (await import('node:fs/promises')).readFile(new URL('../public/app.js', import.meta.url), 'utf8')
const browser = await chromium.launch({ executablePath: process.env.LOAM_CHROME, headless: true, args: ['--no-sandbox', '--disable-dev-shm-usage'] })
const results = []
try {
  for (const width of [390, 1440]) for (const theme of ['light', 'dark']) {
    const app = await oneProductFixture(), context = await browser.newContext({ viewport: { width, height: 900 }, colorScheme: theme,
      isMobile: width === 390, hasTouch: width === 390 })
    await context.route('**/app.js', route => route.fulfill({ contentType: 'text/javascript', body: source + '\nglobalThis.__focusThreads = threads;' }))
    const page = await context.newPage(), errors = []
    const screenshots = []
    page.setDefaultTimeout(12000)
    page.on('pageerror', e => errors.push(e.message))
    const shot = async name => {
      await page.evaluate(async () => { await document.fonts.ready; await new Promise(requestAnimationFrame); await new Promise(requestAnimationFrame) })
      const file = `${name}-${width}-${theme}.png`
      await page.screenshot({ path: path.join(out, file), animations: 'disabled' })
      return file
    }
    try {
      await page.goto(`${app.url}/threads/a-quieter-week`)
      const draft = page.locator('#draft')
      await draft.waitFor()
      await page.locator('[data-message-id="m3"]').waitFor()
      if (width === 1440) {
        await page.waitForFunction(() => document.activeElement?.id === 'draft')
        const before = await page.evaluate(() => ({ y: scrollY, top: document.querySelector('.tt-stream').scrollTop }))
        await page.evaluate(() => __focusThreads.open('a-quieter-week'))
        await page.waitForFunction(() => document.activeElement?.id === 'draft')
        const after = await page.evaluate(() => ({ y: scrollY, top: document.querySelector('.tt-stream').scrollTop }))
        assert.equal(after.y, before.y, 'focus does not move the document scroll position')
        await page.evaluate(() => __focusThreads.open('a-quieter-week', { message: 'm3', focusMessage: true }))
        await page.waitForFunction(() => document.activeElement?.getAttribute('data-message-id') === 'm3')
      } else {
        await page.waitForTimeout(250)
        assert.notEqual(await draft.evaluate(node => document.activeElement === node), true, 'touch opening does not raise the keyboard')
      }
      screenshots.push(await shot('opened-thread'))

      if (width === 1440) {
        const createPath = async (persona) => {
          let release
          const gate = new Promise(resolve => { release = resolve })
          await page.route('**/api/threads', async route => {
            if (route.request().method() !== 'POST') return route.continue()
            await gate
            await route.continue()
          })
          await page.evaluate(persona ? id => { void __focusThreads.create(id) } : () => { void __focusThreads.create(null) }, persona)
          await page.waitForFunction(() => document.activeElement?.id === 'draft' && !document.querySelector('#draft').disabled)
          await draft.fill(persona ? 'Typed with agent' : 'Typed without agent')
          await draft.evaluate(node => {
            const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT), text = walker.nextNode()
            const range = document.createRange(); range.setStart(text, 5); range.collapse(true)
            const selection = getSelection(); selection.removeAllRanges(); selection.addRange(range)
          })
          assert.equal(await draft.evaluate(() => getSelection().anchorOffset), 5)
          release()
          await page.waitForFunction(() => __focusThreads.st.open?.thread.id !== 'new-thread')
          await page.waitForFunction(() => document.activeElement?.id === 'draft' && !__focusThreads.st.open?.creating)
          assert.equal(await draft.evaluate(node => node.textContent), persona ? 'Typed with agent' : 'Typed without agent')
          assert.equal(await draft.evaluate(() => getSelection().anchorOffset), 5, 'caret survives the temporary-to-real thread transition')
          assert.equal(await draft.evaluate(() => getSelection().focusOffset), 5)
          await page.unroute('**/api/threads')
        }
        await createPath(null)
        screenshots.push(await shot('new-thread-no-agent'))
        await createPath('sprout')
        screenshots.push(await shot('new-thread-with-agent'))
        await page.evaluate(() => { void __focusThreads.create('sprout', { draft: 'A ready note' }) })
        await page.waitForFunction(() => document.activeElement?.id === 'draft' && document.querySelector('#draft')?.textContent === 'A ready note'
          && __focusThreads.st.open?.thread.id !== 'new-thread' && !__focusThreads.st.open?.creating)
        assert.equal(await draft.evaluate(node => getSelection().anchorOffset), 'A ready note'.length, 'preset draft remains focused with its caret at the end')
      }
      assert.deepEqual(errors, [])
      results.push({ width, theme, openFocused: width === 1440, touchStayedUnfocused: width === 390,
        createdWithAndWithoutAgent: width === 1440, screenshots })
    } finally { await context.close(); await app.close() }
  }
} finally { await browser.close() }
await writeFile(path.join(out, 'results.json'), JSON.stringify(results, null, 2) + '\n')
console.log(JSON.stringify(results, null, 2))
