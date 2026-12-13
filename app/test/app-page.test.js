import test from 'node:test'
import assert from 'node:assert/strict'
import { appAgainst, closing, fakeBroker } from './harness.js'
import {
  resolveOpenTarget,
  resolveDraftTarget,
  openSurface,
  consumePendingAppDraft,
  createAppHostBridge,
  APP_DRAFT_STORAGE_KEY,
} from '../public/app-bridge.js'
import { renderLoamAppJS } from '../src/app-page.js'
import { readFile } from 'node:fs/promises'

test('GET and HEAD /loam-app.css deliver fonts, core tokens, installed themes, and app root contract', async (t) => {
  const broker = await fakeBroker({
    'GET /v1/plugins': (_, res) => res.end(JSON.stringify({
      plugins: [
        {
          id: 'custom-ink',
          name: 'Custom Ink',
          author: 'Maker',
          version: '1.0.0',
          api: 0,
          kind: ['theme'],
          layer: 'yours',
          effective: true,
          on: true,
          broken: null,
        },
      ],
    })),
    'GET /v1/plugins/custom-ink/files/theme.css': (_, res) => {
      res.writeHead(200, { 'content-type': 'text/css; charset=utf-8' })
      res.end(':root[data-look="custom-ink"] { --radius-md: 11px; }\n')
    },
  })
  const app = await appAgainst(broker)
  t.after(closing(app, broker))

  const res = await fetch(`${app.url}/loam-app.css`)
  assert.equal(res.status, 200)
  assert.match(res.headers.get('content-type'), /text\/css/)
  assert.equal(res.headers.get('cache-control'), 'no-store')
  const css = await res.text()
  assert.match(css, /@font-face/)
  assert.match(css, /--paper-page:/)
  assert.match(css, /:root\[data-look="latte"\]/)
  assert.match(css, /:root\[data-look="custom-ink"\].*--radius-md:\s*11px/)
  assert.match(css, /--reading-ground:\s*var\(--paper-page\)/)
  assert.match(css, /:root\[data-loam-frame="pane"\][\s\S]*--reading-ground:\s*var\(--paper-pane\)/)
  assert.match(css, /--loam-safe-top:\s*env\(safe-area-inset-top,\s*0px\)/)
  assert.match(css, /:root\[data-loam-framed\][\s\S]*--loam-safe-top:\s*0px/)
  assert.match(css, /:where\(body\)/)

  const head = await fetch(`${app.url}/loam-app.css`, { method: 'HEAD' })
  assert.equal(head.status, 200)
  assert.equal(await head.text(), '')
})

test('GET and HEAD /loam-app.js embed live appearance boot state with no-store and survive broker outage', async (t) => {
  let down = false
  const broker = await fakeBroker({
    'GET /v1/settings/appearance': (_, res) => {
      if (down) {
        res.writeHead(503, { 'content-type': 'application/json' })
        return res.end(JSON.stringify({ error: 'down' }))
      }
      res.end(JSON.stringify({
        desktop: { mode: 'dark', size: 100, theme: 'plain' },
        phone: { mode: 'light', size: 100, theme: 'latte' },
      }))
    },
  })
  const app = await appAgainst(broker)
  t.after(closing(app, broker))

  const res = await fetch(`${app.url}/loam-app.js`)
  assert.equal(res.status, 200)
  assert.match(res.headers.get('content-type'), /text\/javascript/)
  assert.equal(res.headers.get('cache-control'), 'no-store')
  const js = await res.text()
  assert.match(js, /"theme":"plain"/)
  assert.match(js, /"mode":"dark"/)
  assert.match(js, /globalThis\.loam\s*=\s*api/)
  assert.doesNotMatch(js, /BROKER_TOKEN/)

  // Valid JavaScript syntax check via Function constructor.
  assert.doesNotThrow(() => new Function(js))

  const head = await fetch(`${app.url}/loam-app.js`, { method: 'HEAD' })
  assert.equal(head.status, 200)
  assert.equal(await head.text(), '')

  // Broker error falls back cleanly to default values instead of 500.
  down = true
  const fallback = await fetch(`${app.url}/loam-app.js`)
  assert.equal(fallback.status, 200)
  const fallbackJs = await fallback.text()
  assert.match(fallbackJs, /"theme":"latte"/)
})

test('resolveOpenTarget validates and builds canonical URLs for files, threads, apps, and settings', () => {
  assert.deepEqual(resolveOpenTarget({ file: '40_PROJECTS/Plan & Notes.md' }), {
    kind: 'file',
    root: 'vault',
    path: '40_PROJECTS/Plan & Notes.md',
    heading: null,
    href: '/files/vault/40_PROJECTS/Plan%20%26%20Notes.md',
  })
  assert.deepEqual(resolveOpenTarget({ file: '/Notes/C# guide.md', heading: '#Install steps' }), {
    kind: 'file',
    root: 'vault',
    path: 'Notes/C# guide.md',
    heading: 'Install steps',
    href: '/files/vault/Notes/C%23%20guide.md#Install%20steps',
  })
  assert.deepEqual(resolveOpenTarget({ file: 'sprout/plan.md', root: 'spaces' }), {
    kind: 'file',
    root: 'spaces',
    path: 'sprout/plan.md',
    heading: null,
    href: '/files/spaces/sprout/plan.md',
  })
  assert.deepEqual(resolveOpenTarget({ file: '' }), {
    kind: 'file',
    root: 'vault',
    path: '',
    heading: null,
    href: '/files/vault',
  })

  assert.deepEqual(resolveOpenTarget({ thread: 't-abc123' }), {
    kind: 'thread',
    id: 't-abc123',
    message: null,
    href: '/threads/t-abc123',
  })
  assert.deepEqual(resolveOpenTarget({ thread: 't-abc123', message: 'm42' }), {
    kind: 'thread',
    id: 't-abc123',
    message: 'm42',
    href: '/threads/t-abc123?message=m42',
  })

  assert.deepEqual(resolveOpenTarget({ app: 'notes-app' }), {
    kind: 'app',
    id: 'notes-app',
    url: '/x/notes-app/',
    href: '/apps?url=%2Fx%2Fnotes-app%2F',
  })
  assert.deepEqual(resolveOpenTarget({ app: 'notes-app', path: 'day/4?view=compact#top' }), {
    kind: 'app',
    id: 'notes-app',
    url: '/x/notes-app/day/4?view=compact#top',
    href: '/apps?url=%2Fx%2Fnotes-app%2Fday%2F4%3Fview%3Dcompact%23top',
  })

  assert.deepEqual(resolveOpenTarget({ settings: 'root' }), {
    kind: 'settings',
    page: 'root',
    provider: null,
    href: '/settings',
  })
  assert.deepEqual(resolveOpenTarget({ settings: 'plugins', provider: 'notes-app' }), {
    kind: 'settings',
    page: 'plugins',
    provider: 'notes-app',
    href: '/settings/plugins/notes-app',
  })

  // Rejections: traversal, bad roots, conflicting keys, control chars, arbitrary URLs.
  for (const bad of [
    null,
    'Notes/a.md',
    {},
    { file: 'a.md', thread: 't-1' },
    { file: '../secret.md' },
    { file: 'a/./b.md' },
    { file: 'a//b.md' },
    { file: 'a\\b.md' },
    { file: 'a.md', root: 'system' },
    { file: 'a.md', root: '../etc' },
    { thread: '' },
    { thread: '../other' },
    { thread: 'a/b' },
    { thread: 't-1', message: 'a/b' },
    { app: 'Bad_Id' },
    { app: 'notes-app', path: '/../other' },
    { settings: '../evil' },
    { settings: 'plugins', provider: '../evil' },
    { url: 'https://example.test' },
  ]) {
    assert.equal(resolveOpenTarget(bad), null, `expected null for ${JSON.stringify(bad)}`)
  }
})

test('resolveDraftTarget, openSurface, and consumePendingAppDraft validate bounds and TTL', () => {
  assert.deepEqual(resolveDraftTarget({ text: 'Hello' }), { agent: null, text: 'Hello' })
  assert.deepEqual(resolveDraftTarget({ agent: 'sprout', text: 'Check this' }), { agent: 'sprout', text: 'Check this' })
  assert.equal(resolveDraftTarget({ text: '   ' }), null)
  assert.equal(resolveDraftTarget({ text: 'x'.repeat(4001) }), null)
  assert.equal(resolveDraftTarget({ agent: '../bad', text: 'Hi' }), null)

  assert.equal(openSurface({ where: 'auto', originPanel: 'main', canSide: true }), 'side')
  assert.equal(openSurface({ where: 'auto', originPanel: 'side', canSide: true }), 'side')
  assert.equal(openSurface({ where: 'auto', originPanel: 'main', canSide: false }), 'main')
  assert.equal(openSurface({ where: 'main', originPanel: 'main', canSide: true }), 'main')
  assert.equal(openSurface({ where: 'side', originPanel: 'main', canSide: false }), 'main')

  const store = new Map()
  const storage = {
    getItem: (k) => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, v),
    removeItem: (k) => store.delete(k),
  }
  storage.setItem(APP_DRAFT_STORAGE_KEY, JSON.stringify({ agent: 'quill', text: 'Draft note', at: 1000 }))
  assert.deepEqual(consumePendingAppDraft(storage, 10_000), { agent: 'quill', text: 'Draft note' })
  assert.equal(store.has(APP_DRAFT_STORAGE_KEY), false)

  storage.setItem(APP_DRAFT_STORAGE_KEY, JSON.stringify({ agent: 'quill', text: 'Stale', at: 1000 }))
  assert.equal(consumePendingAppDraft(storage, 100_000), null)
  assert.equal(store.has(APP_DRAFT_STORAGE_KEY), false)
})

test('createAppHostBridge accepts only mounted same-origin /x/ apps-embed iframes and only pushes theme to greeted frames', () => {
  const listeners = new Map()
  const postedToApp = []
  const postedToLegacy = []
  const opened = []
  const drafted = []

  const appWin = { postMessage: (msg, origin) => postedToApp.push({ msg, origin }) }
  const legacyWin = { postMessage: (msg, origin) => postedToLegacy.push({ msg, origin }) }
  const evilWin = { postMessage: () => {} }

  const makeFrame = (src, contentWindow, panel = 'main') => ({
    src,
    contentWindow,
    getAttribute: (n) => (n === 'src' ? src : null),
    closest: (sel) => (sel === '[data-panel=side]' && panel === 'side' ? {} : null),
  })

  const appFrame = makeFrame('/x/demo-app/', appWin, 'main')
  const legacyFrame = makeFrame('/x/legacy-app/', legacyWin, 'side')
  const externalFrame = makeFrame('https://other.example.test/', evilWin, 'main')

  const win = {
    location: { origin: 'https://loam.example.test' },
    addEventListener: (type, fn) => listeners.set(type, fn),
    removeEventListener: (type) => listeners.delete(type),
  }
  const doc = {
    querySelectorAll: (sel) => (sel === 'iframe.apps-embed' ? [appFrame, legacyFrame, externalFrame] : []),
  }

  const bridge = createAppHostBridge({
    win,
    doc,
    getThemeState: () => ({ look: 'foundry', mode: 'dark', options: {}, frame: 'pane', safe: { top: 0, right: 0, bottom: 0, left: 0 } }),
    openTarget: (resolved, meta) => opened.push({ resolved, meta }),
    openDraft: (draft, meta) => drafted.push({ draft, meta }),
  })

  const dispatch = (origin, source, data) => listeners.get('message')?.({ origin, source, data })

  // Before hello, sync() posts nothing (legacy apps get zero unexpected messages).
  assert.equal(bridge.sync(), 0)
  assert.equal(postedToLegacy.length, 0)

  // Wrong origin, unknown source, or cross-origin iframe are rejected.
  dispatch('https://evil.example.test', appWin, { loamApp: 'open', target: { file: 'a.md' } })
  dispatch('https://loam.example.test', evilWin, { loamApp: 'open', target: { file: 'a.md' } })
  dispatch('https://loam.example.test', {}, { loamApp: 'open', target: { file: 'a.md' } })
  assert.equal(opened.length, 0)

  // Handshake from /x/demo-app/ pushes theme only to greeted frame.
  dispatch('https://loam.example.test', appWin, { loamApp: 'hello' })
  assert.equal(postedToApp.length, 1)
  assert.equal(postedToApp[0].origin, 'https://loam.example.test')
  assert.equal(postedToApp[0].msg.loamHost, 'theme')
  assert.equal(postedToApp[0].msg.look, 'foundry')
  assert.equal(bridge.sync(), 1)
  assert.equal(postedToLegacy.length, 0)

  // Valid open and draft verbs dispatch cleanly; invalid targets are dropped.
  dispatch('https://loam.example.test', appWin, { loamApp: 'open', target: { file: 'Notes/Plan.md', heading: 'Today' }, where: 'side' })
  dispatch('https://loam.example.test', legacyWin, { loamApp: 'open', target: { thread: 't-99' }, where: 'auto' })
  dispatch('https://loam.example.test', appWin, { loamApp: 'open', target: { file: '../escape.md' } })
  dispatch('https://loam.example.test', appWin, { loamApp: 'draft', agent: 'sprout', text: 'Review this' })

  assert.equal(opened.length, 2)
  assert.equal(opened[0].resolved.href, '/files/vault/Notes/Plan.md#Today')
  assert.equal(opened[0].meta.where, 'side')
  assert.equal(opened[0].meta.originPanel, 'main')
  assert.equal(opened[1].resolved.href, '/threads/t-99')
  assert.equal(opened[1].meta.originPanel, 'side')
  assert.deepEqual(drafted, [{ draft: { agent: 'sprout', text: 'Review this' }, meta: { originPanel: 'main', frame: appFrame } }])

  bridge.dispose()
  assert.equal(listeners.size, 0)
})

test('renderLoamAppJS client code escapes HTML script breakers safely', async () => {
  const sunSource = await readFile(new URL('../public/sun.js', import.meta.url), 'utf8')
  const js = renderLoamAppJS({
    boot: {
      values: { phone: { mode: 'light', theme: 'latte' }, desktop: { mode: 'dark', theme: 'plain' } },
      themes: [{ id: 'latte' }, { id: 'plain' }],
      timeZone: '</script><script>alert(1)</script>',
    },
    sunSource,
  })
  assert.doesNotMatch(js, /<\/script>/)
  assert.doesNotThrow(() => new Function(js))
})
