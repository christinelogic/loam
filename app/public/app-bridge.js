// Host-side bridge for plugin app iframes (/x/<id>/).
// Validates structured navigation, draft, and theme-sync messages posted by
// `/loam-app.js` from mounted same-origin `iframe.apps-embed` documents.

import { filesHref } from './files.js'
import { threadHref } from './thread-opening.js'
import { appURL, pluginAppRoot } from './apps.js'

export const APP_DRAFT_STORAGE_KEY = 'loam.app.draft'
export const APP_DRAFT_TTL_MS = 60_000
export const APP_DRAFT_MAX_CHARS = 4000

const FILE_ROOT_RE = /^@[a-z0-9][a-z0-9._-]*$/
const PLUGIN_ID_RE = /^[a-z][a-z0-9-]*$/
const SETTINGS_PAGE_RE = /^[a-z][a-z0-9-]*$/
const PROVIDER_RE = /^[a-z0-9][a-z0-9._-]*$/i
const AGENT_RE = /^[a-z0-9][a-z0-9._-]*$/i
const SAFE_ID_RE = /^[^\s/\\?#\u0000-\u001f\u007f]+$/
const CTRL_OR_BS_RE = /[\\\u0000-\u001f\u007f]/
const CTRL_WS_BS_RE = /[\\\s\u0000-\u001f\u007f]/

function normalizeFileTarget(target) {
  if (typeof target.file !== 'string') return null
  const root = target.root === undefined || target.root === null || target.root === '' ? 'vault' : target.root
  if (typeof root !== 'string' || (root !== 'vault' && root !== 'spaces' && !FILE_ROOT_RE.test(root))) return null
  const raw = target.file.trim()
  if (CTRL_OR_BS_RE.test(raw)) return null
  const trimmed = raw.replace(/^\/+|\/+$/g, '')
  let path = ''
  if (trimmed) {
    const parts = trimmed.split('/')
    if (parts.some((seg) => !seg || seg === '.' || seg === '..')) return null
    path = parts.join('/')
  }
  let heading = null
  if (target.heading !== undefined && target.heading !== null && target.heading !== '') {
    if (typeof target.heading !== 'string' || CTRL_OR_BS_RE.test(target.heading)) return null
    const cleanHeading = target.heading.replace(/^#/, '').trim()
    if (cleanHeading.length > 200) return null
    if (cleanHeading) heading = cleanHeading
  }
  const base = filesHref(root, path)
  const href = heading ? `${base}#${encodeURIComponent(heading)}` : base
  return { kind: 'file', root, path, heading, href }
}

function normalizeThreadTarget(target) {
  if (typeof target.thread !== 'string') return null
  const id = target.thread.trim()
  if (!id || id === '.' || id === '..' || !SAFE_ID_RE.test(id)) return null
  let message = null
  if (target.message !== undefined && target.message !== null && target.message !== '') {
    if (typeof target.message !== 'string') return null
    const msg = target.message.trim()
    if (!msg || msg === '.' || msg === '..' || !SAFE_ID_RE.test(msg)) return null
    message = msg
  }
  const base = threadHref(id)
  const href = message ? `${base}?message=${encodeURIComponent(message)}` : base
  return { kind: 'thread', id, message, href }
}

function normalizeAppTarget(target) {
  if (typeof target.app !== 'string') return null
  const id = target.app.trim()
  if (!PLUGIN_ID_RE.test(id)) return null
  let sub = '/'
  if (target.path !== undefined && target.path !== null && target.path !== '') {
    if (typeof target.path !== 'string' || CTRL_WS_BS_RE.test(target.path)) return null
    const raw = target.path.startsWith('/') ? target.path : `/${target.path}`
    const cut = raw.search(/[?#]/)
    const pathPart = cut >= 0 ? raw.slice(0, cut) : raw
    const tail = cut >= 0 ? raw.slice(cut) : ''
    if (pathPart.split('/').some((seg) => seg === '.' || seg === '..')) return null
    sub = `${pathPart}${tail}`
  }
  const url = appURL(`/x/${id}${sub}`)
  if (!url) return null
  return { kind: 'app', id, url, href: `/apps?url=${encodeURIComponent(url)}` }
}

function normalizeSettingsTarget(target) {
  if (typeof target.settings !== 'string') return null
  const page = target.settings.trim()
  if (!SETTINGS_PAGE_RE.test(page)) return null
  let provider = null
  if (target.provider !== undefined && target.provider !== null && target.provider !== '') {
    if (typeof target.provider !== 'string') return null
    const clean = target.provider.trim()
    if (!PROVIDER_RE.test(clean)) return null
    provider = clean
  }
  const href = page === 'root' && !provider
    ? '/settings'
    : `/settings/${encodeURIComponent(page)}${provider ? `/${encodeURIComponent(provider)}` : ''}`
  return { kind: 'settings', page, provider, href }
}

export function resolveOpenTarget(target) {
  if (!target || typeof target !== 'object' || Array.isArray(target)) return null
  const kinds = ['file', 'thread', 'app', 'settings'].filter((k) => target[k] !== undefined && target[k] !== null)
  if (kinds.length !== 1) return null
  if (kinds[0] === 'file') return normalizeFileTarget(target)
  if (kinds[0] === 'thread') return normalizeThreadTarget(target)
  if (kinds[0] === 'app') return normalizeAppTarget(target)
  return normalizeSettingsTarget(target)
}

export function resolveDraftTarget(payload) {
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return null
  if (typeof payload.text !== 'string' || !payload.text.trim() || payload.text.length > APP_DRAFT_MAX_CHARS) return null
  let agent = null
  if (payload.agent !== undefined && payload.agent !== null && payload.agent !== '') {
    if (typeof payload.agent !== 'string') return null
    const clean = payload.agent.trim()
    if (!AGENT_RE.test(clean)) return null
    agent = clean
  }
  return { agent, text: payload.text }
}

export function openSurface({ where = 'auto', originPanel = 'main', canSide = false } = {}) {
  if (where === 'main') return 'main'
  if (where === 'side') return canSide ? 'side' : 'main'
  return canSide ? 'side' : 'main'
}

export function consumePendingAppDraft(storage = globalThis.sessionStorage, now = Date.now()) {
  try {
    const raw = storage?.getItem?.(APP_DRAFT_STORAGE_KEY)
    if (!raw) return null
    storage.removeItem(APP_DRAFT_STORAGE_KEY)
    const parsed = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object') return null
    if (!Number.isFinite(parsed.at) || Math.abs(now - parsed.at) > APP_DRAFT_TTL_MS) return null
    return resolveDraftTarget(parsed)
  } catch {
    return null
  }
}

export function createAppHostBridge({
  win = globalThis.window,
  doc = globalThis.document,
  getThemeState = () => null,
  openTarget = () => {},
  openDraft = () => {},
} = {}) {
  const greeted = new WeakSet()

  function pluginFrames() {
    const origin = win?.location?.origin
    if (!origin || !doc?.querySelectorAll) return []
    const out = []
    for (const frame of doc.querySelectorAll('iframe.apps-embed')) {
      const src = frame.getAttribute?.('src') ?? frame.src ?? ''
      if (!src) continue
      let url
      try { url = new URL(src, origin) } catch { continue }
      if (url.origin !== origin || !pluginAppRoot(url.pathname)) continue
      out.push(frame)
    }
    return out
  }

  function findSender(source) {
    if (!source) return null
    for (const frame of pluginFrames()) {
      if (frame.contentWindow === source) {
        const originPanel = frame.closest?.('[data-panel=side]') ? 'side' : 'main'
        return { frame, originPanel }
      }
    }
    return null
  }

  function pushTheme(frame) {
    const origin = win?.location?.origin
    const target = frame?.contentWindow
    if (!origin || !target || !greeted.has(target)) return false
    const state = getThemeState(frame)
    if (!state) return false
    try {
      target.postMessage({ loamHost: 'theme', ...state }, origin)
      return true
    } catch {
      return false
    }
  }

  function sync() {
    let sent = 0
    for (const frame of pluginFrames()) {
      if (pushTheme(frame)) sent++
    }
    return sent
  }

  function onMessage(event) {
    const origin = win?.location?.origin
    if (!origin || event.origin !== origin) return
    const data = event.data
    if (!data || typeof data !== 'object' || typeof data.loamApp !== 'string') return
    const sender = findSender(event.source)
    if (!sender) return
    if (data.loamApp === 'hello') {
      greeted.add(event.source)
      pushTheme(sender.frame)
      return
    }
    if (data.loamApp === 'open') {
      const resolved = resolveOpenTarget(data.target)
      if (!resolved) return
      const where = ['auto', 'main', 'side'].includes(data.where) ? data.where : 'auto'
      openTarget(resolved, { where, originPanel: sender.originPanel, frame: sender.frame })
      return
    }
    if (data.loamApp === 'draft') {
      const draft = resolveDraftTarget(data)
      if (!draft) return
      openDraft(draft, { originPanel: sender.originPanel, frame: sender.frame })
    }
  }

  win?.addEventListener?.('message', onMessage)
  return {
    sync,
    dispose() {
      win?.removeEventListener?.('message', onMessage)
    },
  }
}
