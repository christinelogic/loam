// Stable app-page contract served at `/loam-app.css` and `/loam-app.js`.
// Lets any plugin app (`/x/<id>/`) adopt the owner's live theme and ask Loam
// to open files, threads, apps, Settings, or an unsent chat draft — both
// inside Apps and when opened directly.

import { appearanceValues } from './appearance.js'

export const APP_PAGE_CSS = `/* Loam app page contract: colour scheme, shell ground, safe areas. */
:root {
  color-scheme: light;
  --reading-ground: var(--paper-page);
  --loam-safe-top: env(safe-area-inset-top, 0px);
  --loam-safe-right: env(safe-area-inset-right, 0px);
  --loam-safe-bottom: env(safe-area-inset-bottom, 0px);
  --loam-safe-left: env(safe-area-inset-left, 0px);
}
:root[data-theme="dark"] {
  color-scheme: dark;
}
:root[data-loam-frame="pane"] {
  --reading-ground: var(--paper-pane);
}
:root[data-loam-framed] {
  --loam-safe-top: 0px;
}
:where(body) {
  background: var(--reading-ground);
  color: var(--paper-ink);
  font-family: var(--font-body);
}
`

export function renderLoamAppCSS({ fontsCss = '', tokensCss = '', themesCss = '' } = {}) {
  return [fontsCss, tokensCss, themesCss, APP_PAGE_CSS].filter(Boolean).join('\n')
}

export async function appAppearanceBoot(
  broker,
  themes = [{ id: 'latte', name: 'Latte' }, { id: 'plain', name: 'Plain' }],
  installation = {},
) {
  let raw = null
  try {
    const out = await broker.json('GET', '/v1/settings/appearance', undefined, { signal: AbortSignal.timeout(3000) })
    if (out.status === 200) raw = JSON.parse(out.body)
  } catch { /* Fall back to default appearance values when the broker is unavailable. */ }
  const minimalThemes = themes.map((t) => ({
    id: t.id,
    ...(Array.isArray(t.options) && t.options.length ? { options: t.options } : {}),
  }))
  return {
    values: appearanceValues(raw, themes),
    themes: minimalThemes,
    timeZone: typeof installation?.timeZone === 'string' && installation.timeZone ? installation.timeZone : 'UTC',
  }
}

export function renderLoamAppJS({ boot, sunSource = '' } = {}) {
  const bootJson = JSON.stringify(boot ?? { values: appearanceValues(null), themes: [{ id: 'latte' }, { id: 'plain' }], timeZone: 'UTC' })
    .replaceAll('<', '\\u003c')
    .replaceAll('\u2028', '\\u2028')
    .replaceAll('\u2029', '\\u2029')

  return `// Loam app page bridge: live theme + host navigation verbs.
;(function () {
  if (globalThis.loam && globalThis.loam.__loamApp) return
  var BOOT = ${bootJson}
  ${sunSource}

  var root = document.documentElement
  var sun = globalThis.LoamSun
  var CORE_THEMES = { latte: true, plain: true }
  var SLUG_RE = /^[a-z][a-z0-9-]*$/
  var CHOICE_RE = /^[a-z0-9-]+$/
  var FILE_ROOT_RE = /^@[a-z0-9][a-z0-9._-]*$/
  var PROVIDER_RE = /^[a-z0-9][a-z0-9._-]*$/i
  var AGENT_RE = /^[a-z0-9][a-z0-9._-]*$/i
  var SAFE_ID_RE = /^[^\\s/\\\\?#\\u0000-\\u001f\\u007f]+$/
  var CTRL_OR_BS_RE = /[\\\\\\u0000-\\u001f\\u007f]/
  var CTRL_WS_BS_RE = /[\\\\\\s\\u0000-\\u001f\\u007f]/
  var MARKET_THEME_RE = /^\\/api\\/marketplace\\/[a-z][a-z0-9-]*\\/theme\\.css$/
  var MARKET_FONTS_RE = /^\\/api\\/marketplace\\/[a-z][a-z0-9-]*\\/fonts\\.css$/
  var DRAFT_KEY = 'loam.app.draft'
  var DRAFT_MAX = 4000

  function sameOriginParent() {
    try {
      if (window.parent && window.parent !== window && window.parent.location.origin === window.location.origin) {
        return window.parent
      }
    } catch {}
    return null
  }

  var hostWin = sameOriginParent()
  var hostRoot = null
  try { hostRoot = hostWin && hostWin.document ? hostWin.document.documentElement : null } catch {}
  var framed = Boolean(hostWin && (
    (window.frameElement && window.frameElement.classList && window.frameElement.classList.contains('apps-embed')) ||
    (hostRoot && hostRoot.dataset && hostRoot.dataset.look)
  ))

  function detectFrameKind() {
    if (!framed) return 'standalone'
    try {
      if (window.frameElement && window.frameElement.closest && window.frameElement.closest('.pane')) return 'pane'
    } catch {}
    return 'phone'
  }

  var loadedThemes = new Set((BOOT.themes || []).map(function (t) { return t.id }))
  var loadedFonts = new Set()
  var listeners = new Set()
  var deviceKind = globalThis.matchMedia && globalThis.matchMedia('(pointer: coarse)').matches ? 'phone' : 'desktop'
  var mediaQuery = globalThis.matchMedia ? globalThis.matchMedia('(prefers-color-scheme: dark)') : null
  var standaloneValues = BOOT.values || { phone: { mode: 'system', theme: 'latte' }, desktop: { mode: 'system', theme: 'latte' } }
  var sunTimer = null
  var lastRefresh = 0
  var hostReplied = false
  var current = { look: 'latte', mode: 'light', options: {}, framed: framed, frame: detectFrameKind() }
  var lastSig = ''

  function cleanOptions(raw) {
    var out = {}
    if (!raw || typeof raw !== 'object') return out
    var keys = Object.keys(raw).sort()
    for (var i = 0; i < keys.length; i++) {
      var k = keys[i], v = raw[k]
      if (SLUG_RE.test(k) && typeof v === 'string' && CHOICE_RE.test(v)) out[k] = v
    }
    return out
  }

  function manifestOptionsFor(look, savedOptions) {
    var theme = (BOOT.themes || []).find(function (t) { return t.id === look })
    if (!theme) return cleanOptions(savedOptions && savedOptions[look])
    var out = {}
    if (!Array.isArray(theme.options)) return out
    for (var i = 0; i < theme.options.length; i++) {
      var opt = theme.options[i]
      var chosen = savedOptions && savedOptions[look] ? savedOptions[look][opt.id] : null
      var ok = chosen && Array.isArray(opt.choices) && opt.choices.some(function (c) { return c.id === chosen })
      out[opt.id] = ok ? chosen : opt.default
    }
    return out
  }

  function readParentState() {
    if (!hostRoot) return null
    var look = SLUG_RE.test(hostRoot.dataset.look || '') ? hostRoot.dataset.look : 'latte'
    var mode = hostRoot.dataset.theme === 'dark' ? 'dark' : 'light'
    var options = {}
    for (var i = 0; i < hostRoot.attributes.length; i++) {
      var a = hostRoot.attributes[i]
      if (a.name.startsWith('data-option-')) {
        var key = a.name.slice('data-option-'.length)
        if (SLUG_RE.test(key) && CHOICE_RE.test(a.value)) options[key] = a.value
      }
    }
    var themeCss = null
    var fontsCss = null
    try {
      var pDoc = hostWin.document
      if (pDoc && pDoc.querySelector) {
        var tLink = pDoc.querySelector('link[href^="/api/marketplace/' + look + '/theme.css"]')
        if (tLink) themeCss = '/api/marketplace/' + look + '/theme.css'
        var fLink = pDoc.querySelector('link[href^="/api/marketplace/' + look + '/fonts.css"]')
        if (fLink) fontsCss = '/api/marketplace/' + look + '/fonts.css'
      }
    } catch {}
    return { look: look, mode: mode, options: options, frame: detectFrameKind(), themeCss: themeCss, fontsCss: fontsCss }
  }

  function computeStandaloneState() {
    clearTimeout(sunTimer)
    sunTimer = null
    var localSun = sun && sun.local ? sun.local(deviceKind) : {}
    var base = (standaloneValues && standaloneValues[deviceKind]) || { mode: 'system', theme: 'latte' }
    var merged = Object.assign({}, base, localSun)
    var look = SLUG_RE.test(merged.theme || '') ? merged.theme : 'latte'
    var modePref = merged.mode || 'system'
    var mode = 'light'
    if (modePref === 'sun' && sun && sun.state) {
      var loc = (localSun && localSun.location) || (standaloneValues && standaloneValues.location) || sun.fallback(BOOT.timeZone)
      var solar = sun.state(Date.now(), loc)
      mode = solar.mode === 'dark' ? 'dark' : 'light'
      if (Number.isFinite(solar.next)) {
        sunTimer = setTimeout(function () {
          applyState(computeStandaloneState(), true)
        }, Math.max(1000, Math.min(6 * 3600000, Math.ceil(solar.next - Date.now()))))
      }
    } else if (modePref === 'dark') {
      mode = 'dark'
    } else if (modePref === 'light') {
      mode = 'light'
    } else {
      mode = mediaQuery && mediaQuery.matches ? 'dark' : 'light'
    }
    return {
      look: look,
      mode: mode,
      options: manifestOptionsFor(look, merged.options),
      frame: 'standalone',
      themeCss: null,
      fontsCss: null,
    }
  }

  function updateThemeColor() {
    try {
      var bg = getComputedStyle(root).getPropertyValue('--paper-page').trim()
      if (!bg) return
      var meta = document.querySelector('meta[name="theme-color"]')
      if (meta) {
        meta.setAttribute('content', bg)
      } else if (!framed && document.head) {
        meta = document.createElement('meta')
        meta.name = 'theme-color'
        meta.content = bg
        document.head.appendChild(meta)
      }
    } catch {}
  }

  function canDocumentWrite() {
    var cs = document.currentScript
    return document.readyState === 'loading' && Boolean(cs && !cs.async && !cs.defer)
  }

  function ensureTryTheme(href) {
    var existing = document.querySelector('link[data-loam-try-theme]')
    if (!href || !MARKET_THEME_RE.test(href)) {
      if (existing) existing.remove()
      return
    }
    if (existing && existing.getAttribute('href') === href) return
    if (existing) existing.remove()
    if (canDocumentWrite()) {
      document.write('<link rel="stylesheet" data-loam-try-theme href="' + href + '">')
    } else if (document.head) {
      var link = document.createElement('link')
      link.rel = 'stylesheet'
      link.setAttribute('data-loam-try-theme', '')
      link.href = href
      link.onload = updateThemeColor
      document.head.appendChild(link)
    }
  }

  function ensureInstalledTheme(look) {
    if (loadedThemes.has(look) || CORE_THEMES[look]) return
    loadedThemes.add(look)
    if (!document.head) return
    var prev = document.querySelector('link[data-loam-extra-themes]')
    var link = document.createElement('link')
    link.rel = 'stylesheet'
    link.setAttribute('data-loam-extra-themes', '')
    link.href = '/themes.css?v=' + Date.now()
    link.onload = function () {
      if (prev && prev !== link) prev.remove()
      updateThemeColor()
    }
    link.onerror = function () {
      loadedThemes.delete(look)
      link.remove()
    }
    document.head.appendChild(link)
  }

  function ensureFonts(look, fontsCss) {
    if (CORE_THEMES[look] || !SLUG_RE.test(look)) return
    var href = fontsCss && MARKET_FONTS_RE.test(fontsCss) ? fontsCss : '/theme-fonts/' + look + '.css'
    if (loadedFonts.has(href)) return
    loadedFonts.add(href)
    if (canDocumentWrite()) {
      document.write('<link rel="stylesheet" href="' + href + '">')
    } else if (document.head) {
      var link = document.createElement('link')
      link.rel = 'stylesheet'
      link.href = href
      link.onerror = function () { loadedFonts.delete(href); link.remove() }
      document.head.appendChild(link)
    }
  }

  function applySafeAreas(safe) {
    if (!framed || !safe || typeof safe !== 'object') return
    var sides = ['right', 'bottom', 'left']
    for (var i = 0; i < sides.length; i++) {
      var side = sides[i]
      var px = safe[side]
      if (typeof px === 'number' && Number.isFinite(px) && px > 0) {
        root.style.setProperty('--loam-safe-' + side, 'max(env(safe-area-inset-' + side + ', 0px), ' + Math.round(px) + 'px)')
      } else {
        root.style.removeProperty('--loam-safe-' + side)
      }
    }
  }

  function applyState(next, notify) {
    if (!next) return
    var look = SLUG_RE.test(next.look || '') ? next.look : 'latte'
    var mode = next.mode === 'dark' ? 'dark' : 'light'
    var options = cleanOptions(next.options)
    var frame = framed ? (next.frame === 'pane' ? 'pane' : 'phone') : 'standalone'

    root.dataset.look = look
    root.dataset.theme = mode
    root.dataset.loamFrame = frame
    if (framed) root.setAttribute('data-loam-framed', '')
    else root.removeAttribute('data-loam-framed')

    for (var i = root.attributes.length - 1; i >= 0; i--) {
      var attr = root.attributes[i]
      if (attr.name.startsWith('data-option-')) {
        var optName = attr.name.slice('data-option-'.length)
        if (!Object.prototype.hasOwnProperty.call(options, optName)) root.removeAttribute(attr.name)
      }
    }
    var optKeys = Object.keys(options)
    for (var j = 0; j < optKeys.length; j++) {
      var k = optKeys[j]
      if (root.getAttribute('data-option-' + k) !== options[k]) {
        root.setAttribute('data-option-' + k, options[k])
      }
    }

    ensureTryTheme(next.themeCss || null)
    if (!next.themeCss) ensureInstalledTheme(look)
    ensureFonts(look, next.fontsCss || null)
    if (next.safe) applySafeAreas(next.safe)
    updateThemeColor()

    current = { look: look, mode: mode, options: options, framed: framed, frame: frame }
    var sig = JSON.stringify(current)
    if (sig !== lastSig) {
      lastSig = sig
      if (notify) {
        var snap = snapshotTheme()
        listeners.forEach(function (fn) {
          try { fn(snap) } catch {}
        })
      }
    }
  }

  function snapshotTheme() {
    return {
      look: current.look,
      mode: current.mode,
      options: Object.assign({}, current.options),
      framed: current.framed,
      frame: current.frame,
    }
  }

  // ---- Navigation & host verbs ----

  function normalizeTarget(target) {
    if (!target || typeof target !== 'object' || Array.isArray(target)) return null
    var kinds = ['file', 'thread', 'app', 'settings'].filter(function (k) {
      return target[k] !== undefined && target[k] !== null
    })
    if (kinds.length !== 1) return null
    var kind = kinds[0]
    if (kind === 'file') {
      if (typeof target.file !== 'string') return null
      var fRoot = target.root === undefined || target.root === null || target.root === '' ? 'vault' : target.root
      if (typeof fRoot !== 'string' || (fRoot !== 'vault' && fRoot !== 'spaces' && !FILE_ROOT_RE.test(fRoot))) return null
      var raw = target.file.trim()
      if (CTRL_OR_BS_RE.test(raw)) return null
      var trimmed = raw.replace(/^\\/+|\\/+$/g, '')
      var parts = []
      if (trimmed) {
        parts = trimmed.split('/')
        if (parts.some(function (s) { return !s || s === '.' || s === '..' })) return null
      }
      var heading = null
      if (target.heading !== undefined && target.heading !== null && target.heading !== '') {
        if (typeof target.heading !== 'string' || CTRL_OR_BS_RE.test(target.heading)) return null
        var h = target.heading.replace(/^#/, '').trim()
        if (h.length > 200) return null
        if (h) heading = h
      }
      var cleanPath = parts.join('/')
      var base = ['/files', encodeURIComponent(fRoot)].concat(parts.map(encodeURIComponent)).join('/')
      var href = heading ? base + '#' + encodeURIComponent(heading) : base
      return {
        clean: Object.assign({ file: cleanPath, root: fRoot }, heading ? { heading: heading } : {}),
        href: href,
      }
    }
    if (kind === 'thread') {
      if (typeof target.thread !== 'string') return null
      var tid = target.thread.trim()
      if (!tid || tid === '.' || tid === '..' || !SAFE_ID_RE.test(tid)) return null
      var msg = null
      if (target.message !== undefined && target.message !== null && target.message !== '') {
        if (typeof target.message !== 'string') return null
        var m = target.message.trim()
        if (!m || m === '.' || m === '..' || !SAFE_ID_RE.test(m)) return null
        msg = m
      }
      var tHref = '/threads/' + encodeURIComponent(tid) + (msg ? '?message=' + encodeURIComponent(msg) : '')
      return {
        clean: Object.assign({ thread: tid }, msg ? { message: msg } : {}),
        href: tHref,
      }
    }
    if (kind === 'app') {
      if (typeof target.app !== 'string') return null
      var appId = target.app.trim()
      if (!SLUG_RE.test(appId)) return null
      var sub = '/'
      if (target.path !== undefined && target.path !== null && target.path !== '') {
        if (typeof target.path !== 'string' || CTRL_WS_BS_RE.test(target.path)) return null
        var rawSub = target.path.charAt(0) === '/' ? target.path : '/' + target.path
        var cut = rawSub.search(/[?#]/)
        var pPart = cut >= 0 ? rawSub.slice(0, cut) : rawSub
        var tail = cut >= 0 ? rawSub.slice(cut) : ''
        if (pPart.split('/').some(function (s) { return s === '.' || s === '..' })) return null
        sub = pPart + tail
      }
      var appUrl = '/x/' + appId + sub
      return {
        clean: Object.assign({ app: appId }, sub !== '/' ? { path: sub } : {}),
        href: '/apps?url=' + encodeURIComponent(appUrl),
      }
    }
    if (kind === 'settings') {
      if (typeof target.settings !== 'string') return null
      var page = target.settings.trim()
      if (!SLUG_RE.test(page)) return null
      var prov = null
      if (target.provider !== undefined && target.provider !== null && target.provider !== '') {
        if (typeof target.provider !== 'string') return null
        var p = target.provider.trim()
        if (!PROVIDER_RE.test(p)) return null
        prov = p
      }
      var sHref = page === 'root' && !prov
        ? '/settings'
        : '/settings/' + encodeURIComponent(page) + (prov ? '/' + encodeURIComponent(prov) : '')
      return {
        clean: Object.assign({ settings: page }, prov ? { provider: prov } : {}),
        href: sHref,
      }
    }
    return null
  }

  function parseLoamHref(url) {
    var p = url.pathname
    if (p === '/files' || p === '/files/') return { file: '', root: 'vault' }
    if (p.startsWith('/files/')) {
      var segs = p.slice('/files/'.length).split('/').filter(Boolean)
      try { segs = segs.map(decodeURIComponent) } catch { return null }
      if (!segs.length) return null
      var heading = null
      if (url.hash && url.hash.length > 1) {
        try { heading = decodeURIComponent(url.hash.slice(1)) } catch { heading = url.hash.slice(1) }
      }
      return Object.assign({ root: segs[0], file: segs.slice(1).join('/') }, heading ? { heading: heading } : {})
    }
    var tm = /^\\/threads\\/([^/]+)\\/?$/.exec(p)
    if (tm) {
      var tid
      try { tid = decodeURIComponent(tm[1]) } catch { return null }
      var msg = url.searchParams.get('message')
      return Object.assign({ thread: tid }, msg ? { message: msg } : {})
    }
    if (p === '/apps' && url.searchParams.has('url')) {
      var appRaw = url.searchParams.get('url') || ''
      var am = /^\\/x\\/([a-z][a-z0-9-]*)(\\/[^?#]*)?([?#].*)?$/.exec(appRaw)
      if (am) return { app: am[1], path: (am[2] || '/') + (am[3] || '') }
    }
    if (p === '/settings' || p.startsWith('/settings/')) {
      var sp = p.replace(/\\/+$/, '').split('/').filter(Boolean)
      if (sp.length <= 3) {
        var sec = sp[1] || url.searchParams.get('section') || 'root'
        var prov = sp[2] || url.searchParams.get('provider') || null
        return Object.assign({ settings: sec }, prov ? { provider: prov } : {})
      }
    }
    if (p === '/' && url.searchParams.get('modal') === 'settings') {
      var qSec = url.searchParams.get('section') || 'root'
      var qProv = url.searchParams.get('provider') || null
      return Object.assign({ settings: qSec }, qProv ? { provider: qProv } : {})
    }
    return null
  }

  function hrefOf(target) {
    var resolved = normalizeTarget(target)
    return resolved ? resolved.href : null
  }

  function open(target, event) {
    var resolved = normalizeTarget(target)
    if (!resolved) return false
    var isEvent = Boolean(event && typeof event === 'object' && typeof event.preventDefault === 'function')
    if (isEvent) {
      if ((typeof event.button === 'number' && event.button !== 0) || event.shiftKey) return false
      event.preventDefault()
    }
    var modified = Boolean(isEvent && (event.metaKey || event.ctrlKey))
    var where = ['auto', 'main', 'side', 'tab'].includes(target.where)
      ? target.where
      : (modified ? (framed ? 'main' : 'tab') : 'auto')
    if (where === 'tab') {
      window.open(resolved.href, '_blank', 'noopener,noreferrer')
      return true
    }
    if (framed && hostWin) {
      hostWin.postMessage({ loamApp: 'open', target: resolved.clean, where: where }, window.location.origin)
      return true
    }
    window.location.assign(resolved.href)
    return true
  }

  function draft(input) {
    if (!input || typeof input !== 'object' || Array.isArray(input)) return false
    if (typeof input.text !== 'string' || !input.text.trim() || input.text.length > DRAFT_MAX) return false
    var agent = null
    if (input.agent !== undefined && input.agent !== null && input.agent !== '') {
      if (typeof input.agent !== 'string') return false
      var cleanAgent = input.agent.trim()
      if (!AGENT_RE.test(cleanAgent)) return false
      agent = cleanAgent
    }
    if (framed && hostWin) {
      hostWin.postMessage({ loamApp: 'draft', agent: agent, text: input.text }, window.location.origin)
      return true
    }
    try {
      sessionStorage.setItem(DRAFT_KEY, JSON.stringify({ agent: agent, text: input.text, at: Date.now() }))
    } catch {}
    window.location.assign('/')
    return true
  }

  // ---- Boot & live updates ----

  applyState(framed ? (readParentState() || computeStandaloneState()) : computeStandaloneState(), false)

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () {
      updateThemeColor()
      if (framed && hostWin && !hostReplied) {
        try { hostWin.postMessage({ loamApp: 'hello' }, window.location.origin) } catch {}
      }
    }, { once: true })
  }
  window.addEventListener('load', updateThemeColor, { once: true })

  if (framed && hostWin) {
    window.addEventListener('message', function (event) {
      if (event.origin !== window.location.origin || event.source !== hostWin) return
      var data = event.data
      if (!data || typeof data !== 'object' || data.loamHost !== 'theme') return
      hostReplied = true
      applyState(data, true)
    })
    try { hostWin.postMessage({ loamApp: 'hello' }, window.location.origin) } catch {}
    if (hostRoot && typeof MutationObserver === 'function') {
      try {
        new MutationObserver(function (records) {
          var relevant = records.some(function (r) {
            return r.attributeName === 'data-theme' || r.attributeName === 'data-look' ||
              (r.attributeName && r.attributeName.startsWith('data-option-'))
          })
          if (relevant) applyState(readParentState(), true)
        }).observe(hostRoot, { attributes: true })
      } catch {}
    }
    document.addEventListener('click', function (event) {
      if (event.defaultPrevented || event.button !== 0 || event.shiftKey || event.altKey) return
      var a = event.target && event.target.closest ? event.target.closest('a[href]') : null
      if (!a || a.hasAttribute('download') || (a.target && a.target !== '_self')) return
      var url
      try { url = new URL(a.href, window.location.href) } catch { return }
      if (url.origin !== window.location.origin) return
      var parsed = parseLoamHref(url)
      if (!parsed) return
      open(Object.assign({}, parsed, { where: event.metaKey || event.ctrlKey ? 'main' : 'auto' }), event)
    })
  } else {
    if (mediaQuery) {
      var onMedia = function () { applyState(computeStandaloneState(), true) }
      if (mediaQuery.addEventListener) mediaQuery.addEventListener('change', onMedia)
      else if (mediaQuery.addListener) mediaQuery.addListener(onMedia)
    }
    var refreshStandalone = function () {
      var now = Date.now()
      if (now - lastRefresh < 2000) return
      lastRefresh = now
      fetch('/api/settings/appearance', { credentials: 'same-origin', cache: 'no-store' })
        .then(function (r) { return r.ok ? r.json() : null })
        .then(function (body) {
          if (!body || typeof body !== 'object') return
          standaloneValues = body
          applyState(computeStandaloneState(), true)
        })
        .catch(function () {})
    }
    window.addEventListener('focus', refreshStandalone)
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden) refreshStandalone()
    })
  }

  var api = {
    __loamApp: true,
    open: open,
    href: hrefOf,
    draft: draft,
    onTheme: function (fn) {
      if (typeof fn !== 'function') return function () {}
      listeners.add(fn)
      return function () { listeners.delete(fn) }
    },
  }
  Object.defineProperty(api, 'framed', { enumerable: true, get: function () { return framed } })
  Object.defineProperty(api, 'theme', { enumerable: true, get: snapshotTheme })
  globalThis.loam = api
})()
`
}
