import { firstUseActive } from './first-use.js'
import { historyBackButton } from './panel-history.js'
import { noteDateParts } from './time.js'
import { fileShortcuts } from './store.js'
import { createCoreRegistry } from './core-registrations.js'
import { formatDate, formatTime } from './time.js'
import { segmentedControl } from './chat-ui.js'
import { authenticatedFetch as fetch } from './auth.js'
import { agentName } from './sessions.js'
import { askAgentButton, errorBanner, errorActions } from './error-handoff.js'
// Files: the vault and the agents' spaces, browsed,
// read and edited through the host.
//
// **Every rule is the host's.** Which roots exist, what a row may do
// (`capabilities: {read, download, write, create, rename, delete}`), why it may not
// (`authority`), the revision a save has to name, what a save actually stored —
// each is an answer, and this page draws it. Nothing here decides that a file
// is writable: a Save appears where the host said `write`, a "+" where it said
// `create`, and "Read-only" with the host's reason everywhere else.
//
// The address is the state. `/files/<root>/<segments…>` names a folder or a
// file, each segment percent-encoded on its own, so a page loaded at one,
// refreshed on one or come back to with Back lands where it was. Which of the
// two an address names is the host's to say (`stat`), not the page's to guess
// from a dot in the name.
//
// The host's answers are read in one place — `rootsOf()`, `shortcutsOf()`,
// `rowsOf()`, `nextOf()`, `readOf()`, `resolveOf()` — against the contract in
// the README's Files section. Every row the host sends is one flat shape (see
// there); nothing here unwraps a `row` key or invents a count.

import { h, icon, blob, on, kept } from './ui.js'
import { ownerInitial } from './owner.js'
import { emptyState } from './empty-state.js'
import { copyText } from './clipboard.js'
import { markdown, safeHref, anchorOf, toggleTask } from './markdown.js'
import { createPanelState, resetPanelState, resolveFilePanels, renderHostedPanels, hostFilePanels } from './file-panel.js'
import { startResumableUpload, reconcileUploads, cancelServerUpload, formatBytes, formatRate, formatEta } from './uploads.js'

export { anchorOf, hostFilePanels }
export const FILES_LOCATION_HIDDEN = 'That location is no longer shown.'

export function copyLinkLabel(resource) {
  if (!resource?.shareLink) return 'Checking link…'
  return resource.shareLink.kind === 'Loam link' ? 'Copy app link' : 'Copy link'
}

// The two supported roots use host names and shared semantic colours.
// Home carries short lines; each folder page carries the longer explanation.
export const ROOT_LOOK = {
  vault: {
    name: 'Your files',
    color: 'var(--paper-ink-2)',
    homeDesc: 'Written by you or your agents, for you.',
    desc: 'Everything made for you to read and keep, written by you or your agents.',
  },
  spaces: {
    name: 'Agent files',
    color: 'var(--latte-espresso)',
    homeDesc: 'What your agents keep for themselves.',
    desc: 'What your agents keep for themselves: who they are, what they remember, how they work. Theirs to write, yours to read.',
  },
  large: {
    name: 'Large files',
    color: 'var(--paper-ink-2)',
    homeDesc: 'Big uploads. Kept on this server only: not backed up, not synced to your devices.',
    desc: 'Big uploads kept on this server only: not backed up, not synced to your devices. Agents can read them whenever you attach or link them.',
  },
}

// Why a row is read-only, by the host's `authority`. A `user` file that cannot
// be written is one that is not text, which is the second sentence.
export const AUTHORITY_NOTE = {
  transcripts: 'Conversation records are written by the host. Read them here; they are not edited.',
  persona: 'This belongs to the agent: it writes here, and you read it.',
  runtime: 'The host keeps this. It is shown read-only.',
}

const VIEWABLE_NON_TEXT = new Set(['image', 'pdf', 'audio', 'video', 'html'])

export function readOnlyReason(row) {
  if (capsOf(row).write) return ''
  if (row?.authority && AUTHORITY_NOTE[row.authority]) return AUTHORITY_NOTE[row.authority]
  if (row?.authority === 'user' && row?.kind === 'file') {
    if (VIEWABLE_NON_TEXT.has(viewOf(row))) return ''
    return 'This file can’t be shown here; download it to open.'
  }
  return ''
}

const PAGE = 200

// ------------------------------------------------------------- addresses

// Today's daily note, as the vault already names them: `YYYY-MM-DD.md`, flat in
// the daily folder (Obsidian's default format, which is what that folder
// holds). The date is the person's own, not UTC.
export function dailyNotePath(folder, now = new Date()) {
  return joinPath(folder, `${ymd(now)}.md`)
}

// A new inbox note, named for the minute it was made so two never collide by
// accident; `n` is the suffix tried after a name that was taken.
export function inboxNotePath(folder, now = new Date(), n = 0) {
  const parts = noteDateParts(now)
  const hm = `${parts.hour}${parts.minute}`
  return joinPath(folder, `${ymd(now)} ${hm}${n ? ` ${n + 1}` : ''}.md`)
}

function ymd(d) {
  const parts = noteDateParts(d)
  return `${parts.year}-${parts.month}-${parts.day}`
}

// `/files/<root>/<a>/<b c>` from a root and a path, each segment encoded on its
// own so a `/` inside a name can never become a second segment.
export function filesHref(root, path = '', list = null) {
  if (!root) return '/files'
  const segments = splitPath(path).map(encodeURIComponent)
  const href = ['/files', encodeURIComponent(root), ...segments].join('/')
  return listOf(list) && path !== '' ? `${href}?list=${encodeURIComponent(list)}` : href
}

// The list a file was opened from, when that list is not its folder: a
// plugin's own root (`@<id>`, `files.root`; doc-comments' Shared Docs first).
// Opening a file from one leaves the list column on it, and the file's
// address carries it as `?list=@<id>`, so a reload, Back and Forward come
// back to the same list (2026-11-17). Anything else is no list.
export function listOf(value) {
  return typeof value === 'string' && /^@[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$/.test(value) ? value : null
}

// `?list=` of an address (a full URL, or a path with its search), or null.
export function listFromURL(value) {
  try { return listOf(new URL(value ?? '', 'http://placeholder').searchParams.get('list')) } catch { return null }
}

// The reverse, or `null` for an address that is not a Files one or that names
// a `.`/`..` segment — which this page never makes and never follows.
export function parseFilesPath(pathname) {
  if (pathname === '/files' || pathname === '/files/') return { root: null, path: '' }
  if (!pathname.startsWith('/files/')) return null
  const parts = pathname.slice('/files/'.length).split('/').filter((s) => s !== '')
  let decoded
  try {
    decoded = parts.map(decodeURIComponent)
  } catch {
    return null
  }
  if (decoded.some((s) => s === '.' || s === '..' || s.includes('/') || s.includes('\\') || s.includes('\u0000'))) return null
  const [root, ...rest] = decoded
  return { root, path: rest.join('/') }
}

export function splitPath(path) {
  return String(path ?? '').split('/').filter((s) => s !== '')
}

export function parentOf(path) {
  return splitPath(path).slice(0, -1).join('/')
}

export function nameOf(path) {
  return splitPath(path).at(-1) ?? ''
}

export function joinPath(folder, name) {
  return [...splitPath(folder), ...splitPath(name)].join('/')
}

// A name a person typed for a new file or folder: one segment, no separators,
// nothing that is not a name. The host checks again; this is only so the sheet
// can say so before a request is made.
export function validName(name) {
  const n = String(name ?? '').trim()
  if (n === '' || n === '.' || n === '..') return false
  return !/[\\/\u0000-\u001f\u007f]/.test(n)
}

// A published vault URL — one of the prefixes the app is configured with
// (`FILES_VAULT_URLS`) — read as the vault path it names, so it opens in Files
// rather than leaving the app. Only the exact configured prefix is honoured:
// the rest must be a plain path, with no query and no `.`/`..` segment.
// `{ ref, fragment }` for the resolver, or `null`.
export function vaultUrlRef(raw, prefixes) {
  if (typeof raw !== 'string' || !Array.isArray(prefixes)) return null
  const url = raw.trim()
  for (const p of prefixes) {
    const prefix = String(p ?? '').replace(/\/+$/, '')
    if (!/^https:\/\/[^/?#]+(\/[^?#]*)?$/i.test(prefix)) continue
    if (url.toLowerCase() !== prefix.toLowerCase() && !url.toLowerCase().startsWith(`${prefix.toLowerCase()}/`)) continue
    let rest = url.slice(prefix.length)
    let fragment = null
    const hash = rest.indexOf('#')
    if (hash >= 0) {
      fragment = rest.slice(hash + 1)
      rest = rest.slice(0, hash)
    }
    if (rest.includes('?')) return null
    let parts
    try {
      parts = splitPath(rest).map((s) => decodeURIComponent(s.replace(/\+/g, '%20')))
      if (fragment !== null) fragment = decodeURIComponent(fragment)
    } catch {
      return null
    }
    if (parts.some((s) => s === '.' || s === '..' || /[\\\u0000-\u001f]/.test(s))) return null
    const path = parts.join('/')
    if (path === '') return { ref: '/files/vault', fragment }
    // A path with an extension is exact; one without is how a published note
    // is addressed, and the host's wiki lookup finds the note it names.
    return { ref: extOf(path) ? filesHref('vault', path) : `[[${path}]]`, fragment }
  }
  return null
}

// ------------------------------------------------------- what a row is

export function extOf(name) {
  const m = /\.([A-Za-z0-9]{1,8})$/.exec(String(name ?? ''))
  return m ? m[1].toLowerCase() : ''
}

const TILES = {
  md: ['MD', 'var(--paper-card)', 'var(--paper-ink-2)'],
  markdown: ['MD', 'var(--paper-card)', 'var(--paper-ink-2)'],
  txt: ['TXT', 'var(--paper-card)', 'var(--paper-ink-3)'],
  html: ['HTML', 'var(--paper-card)', 'var(--paper-ink-2)'],
  htm: ['HTML', 'var(--paper-card)', 'var(--paper-ink-2)'],
  csv: ['CSV', 'var(--paper-card)', 'var(--paper-ink-3)'],
  pdf: ['PDF', 'var(--paper-card)', 'var(--paper-ink-2)'],
  json: ['JSON', 'var(--paper-card)', 'var(--paper-ink-3)'],
  jsonl: ['JSONL', 'var(--paper-card)', 'var(--paper-ink-3)'],
  cron: ['CRON', 'var(--paper-card)', 'var(--paper-ink-2)'],
  jpg: ['JPG', 'var(--paper-card)', 'var(--paper-ink-2)'],
  jpeg: ['JPG', 'var(--paper-card)', 'var(--paper-ink-2)'],
  png: ['PNG', 'var(--paper-card)', 'var(--paper-ink-2)'],
}

export function tileOf(name) {
  const ext = extOf(name)
  const known = TILES[ext]
  if (known) return { label: known[0], bg: known[1], fg: known[2] }
  return { label: ext ? ext.toUpperCase().slice(0, 4) : 'FILE', bg: 'var(--paper-card)', fg: 'var(--paper-ink-3)' }
}

export function isFolder(row) {
  return row?.kind === 'folder'
}

// The raster types and PDF this page will draw from bytes, by extension and
// media type both, and the first bytes each must start with. SVG is not here:
// it is a document that can carry script, not a picture.
const DRAWN = {
  png: { type: 'image/png', magic: [[0x89, 0x50, 0x4e, 0x47]] },
  jpg: { type: 'image/jpeg', magic: [[0xff, 0xd8, 0xff]] },
  jpeg: { type: 'image/jpeg', magic: [[0xff, 0xd8, 0xff]] },
  gif: { type: 'image/gif', magic: [[0x47, 0x49, 0x46, 0x38]] },
  webp: { type: 'image/webp', magic: [[0x52, 0x49, 0x46, 0x46]] },
  avif: { type: 'image/avif', magic: [[null, null, null, null, 0x66, 0x74, 0x79, 0x70]] },
  pdf: { type: 'application/pdf', magic: [[0x25, 0x50, 0x44, 0x46, 0x2d]] },
}

export function drawnTypeOf(row) {
  const ext = extOf(row?.name ?? row?.path)
  const want = DRAWN[ext]
  if (!want) return null
  const type = String(row?.media_type ?? '').split(';')[0].trim().toLowerCase()
  // A media type the host sent that disagrees with the extension is not drawn.
  if (type && type !== want.type && !(type === 'image/jpg' && want.type === 'image/jpeg')) return null
  return want
}

export function bytesAre(want, buf) {
  const view = new Uint8Array(buf.slice ? buf.slice(0, 16) : buf)
  return want.magic.some((sig) => sig.every((b, i) => b === null || view[i] === b))
}

// How a file is shown, from its type and name. `text` is read and drawn in a
// field; `markdown` and `html` have a preview beside it; `image` and `pdf` are
// drawn from their bytes; everything else is a download. A file the host says
// can be written is text whatever its extension, because only text is.
export function viewOf(row) {
  const type = String(row?.media_type ?? '').toLowerCase()
  const ext = extOf(row?.name ?? row?.path)
  if (ext === 'md' || ext === 'markdown' || type === 'text/markdown') return 'markdown'
  if (ext === 'html' || ext === 'htm' || type === 'text/html') return 'html'
  if (['png', 'jpg', 'jpeg', 'gif', 'webp', 'avif'].includes(ext)) return 'image'
  if (ext === 'pdf') return 'pdf'
  if (['mp3', 'wav', 'ogg', 'oga', 'm4a', 'flac', 'aac', 'opus', 'weba'].includes(ext) || type.startsWith('audio/')) return 'audio'
  if (['mp4', 'webm', 'mov', 'm4v', 'ogv'].includes(ext) || type.startsWith('video/')) return 'video'
  if (capsOf(row).write) return 'text'
  if (type.startsWith('text/') || /json|yaml|toml|xml/.test(type)) return 'text'
  if (['txt', 'json', 'jsonl', 'csv', 'tsv', 'cron', 'yaml', 'yml', 'toml', 'base', 'canvas', 'js', 'mjs', 'css', 'sh', 'py', 'log', 'ini', 'conf'].includes(ext)) return 'text'
  return 'other'
}

export function capsOf(row) {
  const c = row?.capabilities ?? {}
  return { read: c.read === true, download: c.download === true, write: c.write === true, create: c.create === true, rename: c.rename === true }
}

function canDeleteFile(row) {
  return (row?.root === 'vault' || row?.root === 'large') && row.kind === 'file' && row.capabilities?.delete === true
}

export function sameFileAddress(a, b) {
  return Boolean(a && b && a.root === b.root && a.path === b.path)
}

// The returned `from` is authoritative, including for a folder's descendants.
export function renamedResource(resource, answer) {
  const from = answer?.from
  if (!resource || !from || resource.root !== from.root) return resource
  if (resource.path === from.path) return { ...resource, ...answer, from: undefined }
  if (answer.kind !== 'folder' || !resource.path?.startsWith(`${from.path}/`)) return resource
  const path = answer.path + resource.path.slice(from.path.length)
  return { ...resource, root: answer.root, path, link: filesHref(answer.root, path) }
}

export function renameName(resource, value) {
  const name = String(value ?? '').trim()
  const ext = !isFolder(resource) ? /\.[^.]+$/.exec(resource.name)?.[0] : ''
  return name && name !== '.' && name !== '..' && ext && !name.includes('.') ? name + ext : name
}

export function bytes(n) {
  if (!Number.isFinite(n)) return ''
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`
  if (n < 1024 ** 3) return `${(n / (1024 * 1024)).toFixed(1)} MB`
  return `${(n / 1024 ** 3).toFixed(1)} GB`
}

function when(iso, now = Date.now()) {
  const t = Date.parse(iso ?? '')
  if (!Number.isFinite(t)) return ''
  const s = Math.max(0, (now - t) / 1000)
  if (s < 60) return 'Now'
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`
  if (s < 86400 * 7) return `${Math.floor(s / 86400)}d ago`
  return formatDate(t)
}

// A folder row has no size and no count on the wire, and none is made up.
export function metaOf(row) {
  if (isFolder(row)) return ['Folder', when(row.modified)].filter(Boolean).join(' · ')
  return [bytes(row.size), when(row.modified)].filter(Boolean).join(' · ')
}

// ----------------------------------------------- the host's answers, read

function isRow(r) {
  return Boolean(r) && typeof r.root === 'string' && typeof r.path === 'string' && typeof r.name === 'string' && (r.kind === 'file' || r.kind === 'folder')
}

// `GET /v1/files/roots` → `{roots: [{root, name, description, link,
// capabilities}], shortcuts}`. A root row is not a Row: no path, no kind, no
// count.
export function rootsOf(body) {
  const list = Array.isArray(body?.roots) ? body.roots : []
  return list
    .filter((r) => r && ['vault', 'spaces', 'large'].includes(r.root))
    .map((r) => {
      const look = ROOT_LOOK[r.root] ?? {}
      return {
        root: r.root,
        name: typeof r.name === 'string' && r.name ? r.name : look.name ?? r.root,
        homeDesc: look.homeDesc ?? (typeof r.description === 'string' ? r.description : ''),
        desc: look.desc ?? (typeof r.description === 'string' ? r.description : ''),
        color: look.color ?? 'var(--paper-ink-2)',
        link: typeof r.link === 'string' ? r.link : filesHref(r.root),
        capabilities: r.capabilities ?? null,
      }
    })
}

export function shortcutsOf(body) {
  const list = Array.isArray(body?.shortcuts) ? body.shortcuts : []
  return list.filter((s) => s?.resource?.root !== 'system' && s && typeof s.label === 'string' && isRow(s.resource))
}

export function loamFilesOf(body) {
  const list = Array.isArray(body?.loam_files) ? body.loam_files : []
  return list.filter((x) => x && typeof x.path === 'string' && x.path && isRow(x.resource))
}

export function rowsOf(body) {
  return Array.isArray(body?.entries) ? body.entries.filter(isRow) : []
}

// The next page's cursor, a string to send back verbatim, or `null` on the
// last page. The answer's `cursor` is *this* page's offset and is never it.
export function nextOf(body) {
  return typeof body?.next_cursor === 'string' && body.next_cursor !== '' ? body.next_cursor : null
}

// `read`, `PUT text` and `POST file` answer a bare Row with `text` and
// `revision` (and `provenance` on the writes) beside its fields.
export function readOf(body) {
  const { text, revision, provenance, schedule, ...row } = body ?? {}
  return {
    text: typeof text === 'string' ? text : '',
    revision: typeof revision === 'string' ? revision : null,
    provenance: provenance === true,
    schedule: schedule ?? null,
    row: isRow(row) ? row : null,
  }
}

// `resolve`, by its `status`. A `missing` answer's `root`/`path` are what was
// looked for and never a hit; every key but `status` is optional on it.
export function resolveOf(body) {
  const status = body?.status
  const fragment = typeof body?.fragment === 'string' && body.fragment !== '' ? body.fragment : null
  if (status === 'found' && isRow(body.resource)) return { status, resource: body.resource, fragment }
  if (status === 'ambiguous') {
    const candidates = Array.isArray(body.candidates) ? body.candidates.filter(isRow) : []
    const total = Number.isInteger(body.candidates_total) ? body.candidates_total : candidates.length
    return { status, candidates, total, truncated: body.truncated === true, fragment }
  }
  if (status === 'external') return { status, url: typeof body.url === 'string' ? body.url : '' }
  return {
    status: 'missing',
    reason: typeof body?.reason === 'string' ? body.reason : null,
    target: typeof body?.target === 'string' ? body.target : null,
    root: typeof body?.root === 'string' ? body.root : null,
    path: typeof body?.path === 'string' ? body.path : null,
    truncated: body?.truncated === true,
  }
}

// What a link that leads nowhere says, from what the host said it looked for.
export function missingSentence(ref, r) {
  if (r.reason) return `${ref} cannot be opened: ${r.reason}.`
  if (r.truncated) return `${ref} was not found before the search was cut short.`
  if (r.target) return `There is no note called “${r.target}”.`
  if (r.root && r.path !== null) return `Nothing at ${ROOT_LOOK[r.root]?.name ?? r.root} / ${r.path}.`
  return `${ref} is not a file you can open in Files.`
}

// An external link from the resolver is followed only if it is `http`,
// `https` or `mailto` — the same allowlist as a link in a chat.
export function externalHref(url) {
  return safeHref(url)
}

// ---------------------------------------------------- the formatting bar

// One button of the editor's toolbar applied to a selection: what the field
// holds afterwards and where the selection goes. Pure, so it is tested without
// a field. Wraps (`bold`, `italic`, `link`) act on the selected characters;
// line marks (`heading`, `list`, `quote`) act on every line the selection
// touches, and take the mark off when every one of them already has it.
export const TOOLS = [
  { kind: 'heading', label: 'H', title: 'Heading' },
  { kind: 'bold', label: 'B', title: 'Bold' },
  { kind: 'italic', label: 'I', title: 'Italic' },
  { kind: 'list', glyph: 'list', title: 'List' },
  { kind: 'task', glyph: 'task', title: 'Task' },
  { kind: 'link', label: '🔗\uFE0E', title: 'Link' },
  { kind: 'wikilink', label: '[[ ]]', title: 'Link to a note' },
  { kind: 'code', label: '</>', title: 'Code' },
  { kind: 'quote', label: '❝', title: 'Quote' },
]

const LINE_MARKS = { heading: '## ', list: '- ', quote: '> ', task: '- [ ] ' }

export function formatText(value, start, end, kind) {
  const s = Math.max(0, Math.min(start, end))
  const e = Math.min(value.length, Math.max(start, end))
  const sel = value.slice(s, e)
  const wrap = (open, close, filler) => {
    if (sel.length >= open.length + close.length && sel.startsWith(open) && sel.endsWith(close)) {
      const inner = sel.slice(open.length, sel.length - close.length)
      return { value: value.slice(0, s) + inner + value.slice(e), start: s, end: s + inner.length }
    }
    const inner = sel || filler
    return { value: value.slice(0, s) + open + inner + close + value.slice(e), start: s + open.length, end: s + open.length + inner.length }
  }
  if (kind === 'bold') return wrap('**', '**', 'bold')
  if (kind === 'italic') return wrap('*', '*', 'italic')
  if (kind === 'wikilink') return wrap('[[', ']]', 'note')
  // A selection across lines is a fenced block; within one, a code span.
  if (kind === 'code') return sel.includes('\n') ? wrap('```\n', '\n```', 'code') : wrap('`', '`', 'code')
  if (kind === 'link') {
    const label = sel || 'link'
    const out = `[${label}](url)`
    const at = s + label.length + 3
    return { value: value.slice(0, s) + out + value.slice(e), start: at, end: at + 3 }
  }
  const mark = LINE_MARKS[kind]
  if (!mark) return { value, start, end }
  const lineStart = value.lastIndexOf('\n', s - 1) + 1
  const nl = value.indexOf('\n', e > s && value[e - 1] === '\n' ? e - 1 : e)
  const lineEnd = nl < 0 ? value.length : nl
  const lines = value.slice(lineStart, lineEnd).split('\n')
  const strip = kind === 'heading' ? /^#{1,6} / : kind === 'list' ? /^[-*+] (?!\[[ xX]\] )/ : kind === 'task' ? /^[-*+] \[[ xX]\] / : /^> ?/
  const all = lines.every((l) => strip.test(l))
  // A list item made a task, or a task made a list item, swaps its marker
  // rather than stacking a second one in front of it.
  const bare = (l) => (kind === 'heading' ? l.replace(/^#{1,6} /, '') : kind === 'task' || kind === 'list' ? l.replace(/^[-*+] (\[[ xX]\] )?/, '') : l)
  const next = lines.map((l) => (all ? l.replace(strip, '') : mark + bare(l))).join('\n')
  return { value: value.slice(0, lineStart) + next + value.slice(lineEnd), start: lineStart, end: lineStart + next.length }
}

// --------------------------------------------------------- HTML preview

// The legacy static fallback runs nothing. Live HTML uses a separate content
// authority returned by `/api/files/live`. `/api/files/preview` builds the
// fallback on the server (its own local images
// and stylesheets inlined, within limits) and answers it under a policy of its
// own — `sandbox` (an opaque origin, no scripts, no forms), no network, inline
// styles allowed in that document alone — and the iframe that shows it is
// `sandbox=""` as well. The app's own policy is not loosened for it.
export function previewHref(root, path) {
  return `/api/files/preview?root=${encodeURIComponent(root)}&path=${encodeURIComponent(path)}`
}

export function downloadHref(root, path) {
  return `/api/files/download?root=${encodeURIComponent(root)}&path=${encodeURIComponent(path)}`
}

export function pdfHref(root, path) {
  return `/api/files/pdf?root=${encodeURIComponent(root)}&path=${encodeURIComponent(path)}`
}

export function archiveHref(root, path = '') {
  const qs = new URLSearchParams({ root })
  if (path) qs.set('path', path)
  return `/api/files/archive?${qs}`
}

function archiveFilename(root, path = '') {
  const clean = String(path ?? '').replace(/^\/+|\/+$/g, '')
  const base = clean ? clean.split('/').pop() : (root === 'spaces' ? 'ai-spaces' : 'vault')
  return `${base || 'archive'}.zip`
}

// ------------------------------------------------------------ the module

// How long typing has to pause before the editor saves itself.
export const AUTOSAVE_MS = 1200

export function createFiles({
  registry = createCoreRegistry(),
  api,
  schedule,
  timers = { set: (fn, ms) => globalThis.setTimeout(fn, ms), clear: (t) => globalThis.clearTimeout(t) },
  onResolveTo = null,
  onRead = null,
  onCloseFile = null,
  onRename = null,
  deleteResource = null,
  hasFileDraft = () => false,
  agentLabel = () => null,
  fetchBytes = (href) => fetch(href, { credentials: 'same-origin' }),
  urls = globalThis.URL,
  sendForm = fetchForm,
  triggerDownload = triggerBrowserDownload,
  panelPref = null,
}) {
  let uploads = 0
  let copyNoticeTimer = null
  const st = {
    // What the host takes as an upload (`/api/limits`), null until it says.
    upload: { max: null, types: null, resumableMax: null, resumableChunk: null, largeThreshold: null },
    activeUploadSheet: null,
    interruptedUploads: [],
    roots: { loaded: false, items: [], shortcuts: [], loamFiles: [], workspaceNames: new Map(), error: '' },
    recent: { loaded: false, loading: false, who: 'all', window: 'default', days: [], hasMore: false, usedFallback: false, totalShown: 0, totalWeek: 0, error: '', status: null, expanded: new Set() },
    pinsExpanded: false,
    // The folder being listed. `root: null` is the Files home.
    root: null,
    path: '',
    listing: { key: '', rows: [], folder: null, cursor: null, total: null, loading: false, error: '', status: null },
    // The open file, or null.
    file: null,
    panel: createPanelState(),
    renaming: null,
    // The "+" sheet, the name sheet, a choice between files, a leave question.
    sheet: null,
    // Where Back-to-chat goes.
    returnTo: null,
    notice: '',
    archive: null,
    turn: 0,
  }

  const q = (o) =>
    Object.entries(o)
      .filter(([, v]) => v !== null && v !== undefined && v !== '')
      .map(([k, v]) => `${k}=${encodeURIComponent(v)}`)
      .join('&')

  function pathLabels(root, path, row = null) {
    const parts = splitPath(path)
    const agent = parts[0]
    if (root === 'spaces' && agent && agent !== 'commons' && agent !== 'README.md') {
      const known = row?.root === root && splitPath(row.path)[0] === agent
        ? row.workspace_name ?? (row.path === agent ? row.name : null) : null
      parts[0] = known ?? agentLabel(agent) ?? st.roots.workspaceNames?.get(agent) ?? agentName(null, agent)
    }
    return parts
  }

  let rootsRequest = 0
  let rootsPromise = null
  async function loadRoots() {
    if (rootsPromise) return rootsPromise
    const ticket = ++rootsRequest
    rootsPromise = (async () => {
      try {
        const body = await api('GET', '/files/roots')
        if (ticket !== rootsRequest) return
        const workspaceNames = new Map(Object.entries(body?.workspace_names ?? {}))
        st.roots = { loaded: true, items: rootsOf(body), shortcuts: shortcutsOf(body), loamFiles: loamFilesOf(body), workspaceNames, error: '' }
      } catch (err) {
        if (ticket !== rootsRequest) return
        st.roots = { loaded: true, items: [], shortcuts: [], loamFiles: [], workspaceNames: new Map(), error: err.message, status: err.status }
      } finally {
        if (ticket === rootsRequest) rootsPromise = null
      }
      schedule()
    })()
    return rootsPromise
  }

  let recentRequest = 0
  async function loadRecent(who = st.recent.who, win = st.recent.window) {
    const ticket = ++recentRequest
    st.recent.who = who
    st.recent.window = win
    st.recent.loading = true
    st.recent.error = ''
    st.recent.status = null
    schedule()
    try {
      const body = await api('GET', `/files/recent?${q({ who, window: win })}`)
      if (ticket !== recentRequest) return
      st.recent.days = Array.isArray(body?.days) ? body.days : []
      st.recent.hasMore = body?.has_more === true
      st.recent.usedFallback = body?.used_fallback === true
      st.recent.totalShown = Number.isInteger(body?.total_shown) ? body.total_shown : 0
      st.recent.totalWeek = Number.isInteger(body?.total_week) ? body.total_week : 0
      st.recent.loaded = true
      st.recent.loading = false
      st.recent.error = ''
      st.recent.status = null
    } catch (err) {
      if (ticket !== recentRequest) return
      st.recent.loaded = true
      st.recent.loading = false
      // An older broker without /v1/files/recent leaves Recent empty quietly.
      if (err.status === 404 || err.status === 405) {
        st.recent.days = []
        st.recent.hasMore = false
        st.recent.error = ''
        st.recent.status = null
      } else {
        st.recent.error = err.message
        st.recent.status = err.status
      }
    }
    schedule()
  }

  function setRecentWho(who) {
    if (!['all', 'you', 'agents'].includes(who) || (st.recent.who === who && st.recent.window === 'default' && st.recent.loaded)) return
    st.recent.expanded = new Set()
    return loadRecent(who, 'default')
  }

  function showMoreRecent() {
    return loadRecent(st.recent.who, 'week')
  }

  function toggleRecentGroup(id) {
    if (st.recent.expanded.has(id)) st.recent.expanded.delete(id)
    else st.recent.expanded.add(id)
    schedule()
  }

  function togglePinsExpanded() {
    st.pinsExpanded = !st.pinsExpanded
    schedule()
  }

  function refreshRecentIfLoaded() {
    if (st.recent.loaded) loadRecent(st.recent.who, st.recent.window)
  }

  // A plugin's own root (2026-11-16, `files.root`; doc-comments' Shared
  // Docs first): `@<id>` in the address, listed and drawn by the plugin.
  function pluginRoot(root = st.root) {
    if (typeof root !== 'string' || !root.startsWith('@')) return null
    return registry.entries('files.root', {}).find(r => `@${r.id}` === root) ?? null
  }

  async function loadFolder(more = false, keepRows = false) {
    if (!st.root) return
    if (st.root === 'loam') {
      st.listing = { key: 'loam:', rows: [], folder: null, cursor: null, total: null, loading: false, error: '', status: null }
      await loadRoots()
      return
    }
    const own = pluginRoot()
    if (!own && st.root.startsWith('@')) {
      // A plugin's root whose plugin has not registered yet (a cold load of
      // its address): nothing to ask the host; the plugin draws it when it
      // arrives.
      st.listing = { key: `${st.root}:`, rows: [], folder: null, cursor: null, total: null, loading: true, error: '', status: null }
      schedule()
      return
    }
    if (own) {
      st.listing = { key: `${st.root}:`, rows: [], folder: null, cursor: null, total: null, loading: false, error: '', status: null }
      try { await own.load?.() } catch (err) { st.listing.error = err.message }
      schedule()
      return
    }
    const key = `${st.root}:${st.path}`
    if (!more) st.listing = { key, rows: keepRows ? st.listing.rows : [], folder: keepRows ? st.listing.folder : null, cursor: null, total: null, loading: true, error: '', status: null }
    else st.listing.loading = true
    const listing = st.listing
    schedule()
    try {
      const body = await api('GET', `/files/list?${q({ root: st.root, path: st.path, cursor: more ? st.listing.cursor : null, limit: PAGE })}`)
      if (st.listing !== listing || st.listing.key !== key) return
      st.listing.rows = more ? [...st.listing.rows, ...rowsOf(body)] : rowsOf(body)
      st.listing.cursor = nextOf(body)
      st.listing.total = Number.isInteger(body?.total) ? body.total : null
      st.listing.folder = isRow(body?.folder) ? body.folder : st.listing.folder
      st.listing.loading = false
    } catch (err) {
      if (st.listing !== listing || st.listing.key !== key) return
      st.listing.loading = false
      st.listing.error = err.message
      st.listing.status = err.status
    }
    schedule()
  }

  // Whether leaving the open file would lose something.
  function dirty() {
    if (st.file?.owner?.dirty) return Boolean(st.file.owner.dirty())
    return Boolean(st.file && st.file.draft !== null && st.file.draft !== st.file.saved)
  }

  // A plugin's editor holding the open file (2026-11-16, for doc-comments;
  // any plugin may). While it does, Files' own edits, saves and the field
  // dictation writes into are its: `handlers` is `{dirty(), save(), edit(text),
  // field}`, each optional, `save` returning a promise. The way out of an
  // unsaved edit (`guard`) then waits on its save. Released by `remove()`, or
  // when another file opens.
  let registeredOwner = null
  function own(file, handlers) {
    if (!file || st.file !== file || !handlers) return { remove() {} }
    const registration = registeredOwner = { root: file.root, path: file.path, handlers }
    file.owner = handlers
    return { remove() {
      if (registeredOwner === registration) registeredOwner = null
      if (file.owner === handlers) file.owner = null
      if (st.file?.owner === handlers) st.file.owner = null
    } }
  }
  // A kept plugin editor can be reattached on Back without registering again.
  // Rebind only after its actual field has rejoined the page for this file.
  function resumeOwner() {
    const file = st.file, owner = registeredOwner
    if (owner && file && !file.owner && owner.root === file.root && owner.path === file.path && owner.handlers.field?.isConnected) file.owner = owner.handlers
  }

  // Every way out of an unsaved edit comes through here. Clean, `proceed` runs
  // now and this answers `true`. Dirty, the page's own sheet asks — "Keep
  // editing" or "Leave without saving" — and `proceed` runs only on the
  // second; this answers `false` so the caller stays where it is meanwhile.
  //
  // A file the editor can save is saved on the way out instead: a quiet
  // `saving` sheet holds the way out the caller set, and it is taken the
  // moment the save lands clean. A save that could not land — refused, or a
  // conflict — becomes the question, so nothing is left behind unsaid.
  function guard(proceed) {
    if (!dirty()) {
      proceed?.()
      return true
    }
    const file = st.file
    if (file.caps.write && !file.conflict) {
      const sheet = { kind: 'saving', name: nameOf(file.path), proceed: () => proceed?.() }
      st.sheet = sheet
      const flush = () =>
        save().then(() => {
          if (st.sheet !== sheet) return
          if (st.file === file && !dirty()) return sheet.proceed()
          if (st.file === file && !file.conflict && !file.failed) return flush()
          st.sheet = { ...sheet, kind: 'leave' }
          schedule()
        })
      flush()
      schedule()
      return false
    }
    st.sheet = {
      kind: 'leave',
      name: nameOf(st.file.path),
      proceed: () => {
        st.sheet = null
        if (st.file) st.file.draft = null
        proceed?.()
        schedule()
      },
    }
    schedule()
    return false
  }

  // The open file goes: its object URL, if it had one, is given back.
  function closeFile({ remember = true } = {}) {
    const f = st.file
    if (f && remember) onCloseFile?.(f)
    if (f?.timer) timers.clear(f.timer)
    if (f?.blobUrl) urls?.revokeObjectURL?.(f.blobUrl)
    st.file = null
    resetPanelState(st.panel)
  }

  // Go to an address — a folder, or a file in its folder. `isFile` is known
  // when a row was clicked; an address loaded cold is asked about.
  async function show(root, path = '', { isFile = null, row = null, fragment = null, mode = null, keepFile = false, list = null } = {}) {
    if (!st.renaming?.busy) st.renaming = null
    // The latest place asked for wins: a slow answer about an earlier one must
    // not close a file opened after it.
    const hidden = root === 'system'
    if (hidden) { root = null; path = '' }
    const turn = ++st.turn
    st.notice = hidden ? FILES_LOCATION_HIDDEN : ''
    if (st.sheet?.kind !== 'choose') st.sheet = null
    if (!root) {
      st.root = null
      st.path = ''
      if (!keepFile) closeFile()
      if (!st.roots.loaded) loadRoots()
      loadRecent()
      schedule()
      return
    }
    if (root === 'loam') {
      st.root = 'loam'
      st.path = ''
      st.listing = { key: 'loam:', rows: [], folder: null, cursor: null, total: null, loading: false, error: '', status: null }
      if (!keepFile) closeFile()
      loadRoots()
      schedule()
      return
    }
    if (!st.roots.loaded) loadRoots()
    let kindIsFile = isFile
    let known = row
    // A plugin's root has no folders: a path in it is one of its files, and
    // the host has nothing to say about it (2026-11-17).
    if (kindIsFile === null && path !== '' && typeof root === 'string' && root.startsWith('@')) kindIsFile = true
    if (kindIsFile === null && path !== '') {
      try {
        known = await api('GET', `/files/stat?${q({ root, path })}`)
        if (turn !== st.turn) return
        kindIsFile = !isFolder(known)
      } catch (err) {
        if (turn !== st.turn) return
        // A stat that failed is a folder that failed to list, so the error is
        // drawn where the listing would be and not swallowed.
        st.root = root
        st.path = path
        if (!keepFile) closeFile()
        st.listing = { key: `${root}:${path}`, rows: [], folder: null, cursor: null, total: null, loading: false, error: err.message, status: err.status }
        schedule()
        return
      }
    }
    // A file opened from a list that is not its folder (`list`, a plugin's
    // root) leaves the list column on that list; otherwise it shows the
    // file's folder.
    const from = kindIsFile ? listOf(list) : null
    const listRoot = from ?? root
    const listPath = from ? '' : kindIsFile ? parentOf(path) : path
    if (st.root !== listRoot || st.path !== listPath || st.listing.error || st.listing.key !== `${listRoot}:${listPath}`) {
      st.root = listRoot
      st.path = listPath
      loadFolder()
    }
    if (kindIsFile) {
      if (!(st.file && st.file.root === root && st.file.path === path)) openFile(root, path, known, { fragment, mode })
      else if (fragment) st.file.fragment = fragment
    } else if (!keepFile) closeFile()
    schedule()
  }

  // A row the host answered with on a read or a save is newer than the one
  // the folder was listed with, so the list draws it: its size and its time
  // follow the save rather than the listing.
  function relist(row) {
    const at = st.listing.rows.findIndex((x) => x.root === row.root && x.path === row.path)
    if (at >= 0) st.listing.rows = st.listing.rows.with(at, row)
  }

  let openFileSeq = 0
  async function openFile(root, path, row = null, { fragment = null, mode = null } = {}) {
    if (typeof root === 'string' && root.startsWith('@')) return openPluginFile(root, path, row, { fragment })
    const known = isRow(row) ? row : st.listing.rows.find((x) => x.root === root && x.path === path)
    const r = known ?? { root, path, name: nameOf(path), kind: 'file' }
    const view = viewOf(r)
    const context = { slot: 'projection', root, path, row: r }
    const projection = view === 'markdown'
      ? registry.draw('files.viewer', context).findLast(adapter =>
        typeof adapter?.show === 'function' && typeof adapter.write === 'function' && typeof adapter.offsets === 'function')
      : null
    closeFile({ remember: st.file?.root !== root || st.file.path !== path })
    const file = {
      id: ++openFileSeq,
      root,
      path,
      row: r,
      view,
      projection,
      caps: capsOf(r),
      text: '',
      saved: '',
      draft: null,
      revision: null,
      textLoaded: false,
      metadataLoading: ['html', 'image', 'pdf', 'audio', 'video', 'other'].includes(view) && !known?.capabilities,
      mode: mode === 'edit' || mode === 'preview' ? mode : view === 'markdown' || view === 'html' ? 'preview' : 'edit',
      loading: true,
      error: '',
      status: null,
      saving: false,
      conflict: null,
      flash: '',
      fragment,
      blobUrl: null,
      pdfUrl: null,
      blobError: '',
    }
    st.file = file
    schedule()
    prepareLink(file)
    // A cold panel address may contain only an identity. Non-text views do not
    // call loadText (which returns the row), so fetch metadata alone first.
    if (file.metadataLoading) {
      try {
        const got = await api('GET', `/files/stat?${q({ root, path })}`)
        if (st.file !== file) return
        file.row = got
        file.caps = capsOf(got)
        relist(got)
      } catch (err) {
        if (st.file !== file) return
        file.metadataError = true
        file.error = err.message
        file.status = err.status
        file.loading = false
        schedule()
        return
      } finally { file.metadataLoading = false }
    }
    // Rendering HTML uses the isolated download path, not the text editor.
    // In particular, embedded images can exceed the host's text-read limit.
    if (view === 'html') {
      loadLive(file)
      if (file.mode === 'preview') {
        file.loading = false
        schedule()
        return
      }
    }
    if (view === 'image' || view === 'pdf') return loadBytes(file)
    if (view === 'audio' || view === 'video' || view === 'other') {
      file.loading = false
      schedule()
      return
    }
    await loadText(file)
  }

  // A file of a plugin's own root (`files.root`, 2026-11-17; doc-comments'
  // Shared with me first): the host is never asked about it. Its row is the
  // one the list gave, else the root's `row(path)`; its viewer (the plugin's
  // `files.viewer`) reads and writes it through the plugin. It opens in
  // either panel and has an address like any file: `/files/@<id>/<path>`.
  function openPluginFile(root, path, row = null, { fragment = null } = {}) {
    const own = pluginRoot(root)
    const given = row && typeof row === 'object' ? row : own?.row?.(path) ?? null
    const r = { kind: 'file', name: nameOf(path), ...(given || {}), root, path }
    closeFile()
    st.file = {
      id: ++openFileSeq,
      root, path, row: r, view: viewOf({ ...r, name: nameOf(path) }), caps: capsOf(r), plugin: root.slice(1),
      text: '', saved: '', draft: null, revision: null, textLoaded: true,
      mode: 'preview', loading: false, error: '', status: null, saving: false, conflict: null,
      flash: '', fragment, blobUrl: null, blobError: '',
    }
    schedule()
  }

  async function loadText(file) {
    if (file.textLoaded || file.textLoading) return
    file.textLoading = true
    file.loading = true
    file.error = ''
    schedule()
    try {
      const got = readOf(await api('GET', `/files/read?${q({ root: file.root, path: file.path })}`))
      if (st.file !== file) return
      file.rawText = got.text
      file.text = file.projection?.show(got.text) ?? got.text
      file.saved = file.text
      file.revision = got.revision
      file.textLoaded = true
      if (file.mode === 'edit' && file.draft === null) file.draft = file.text
      if (got.row) {
        file.row = got.row
        file.caps = capsOf(got.row)
        relist(got.row)
      }
      // A schedule opened directly in Files shares the tab's host seen mark.
      // A seen refusal must not hide the file that was successfully read.
      try { await onRead?.(file.row) }
      catch (err) { if (st.file === file) st.notice = err.message }
    } catch (err) {
      if (st.file !== file) return
      file.error = err.message
      file.status = err.status
      file.errorBody = err.body ?? null
    }
    file.textLoading = false
    file.loading = false
    schedule()
  }

  async function openShortcut(shortcut, go) {
    if (shortcut.root === 'system') { go('system', shortcut.path); return }
    const turn = st.turn
    try {
      const row = await api('GET', `/files/stat?${q({ root: shortcut.root, path: shortcut.path })}`)
      if (turn !== st.turn) return
      go(shortcut.root, shortcut.path, { isFile: !isFolder(row), row })
    } catch (err) {
      if (turn !== st.turn) return
      st.notice = err.status === 404 ? `${nameOf(shortcut.path)} has moved or been deleted. You can remove its shortcut from ⋯.` : err.message
      schedule()
    }
  }

  async function loadLive(file = st.file) {
    if (!file || file.view !== 'html') return
    file.liveLoading = true
    file.liveError = ''
    schedule()
    try {
      const body = await api('GET', `/files/live?${q({ root: file.root, path: file.path })}`)
      const target = new URL(body.url)
      if (!['https:', 'http:'].includes(target.protocol) || target.origin === globalThis.location?.origin) throw new Error('Live HTML requires a different origin from this app.')
      file.liveUrl = target.href
      file.liveReload = (file.liveReload ?? 0) + 1
    } catch (err) { file.liveError = err.message }
    file.liveLoading = false
    schedule()
  }

  // A row as a listing would have it (name, size, age, capabilities), for a
  // plugin's root that knows a file only by its address (2026-11-17).
  function stat(root, path) {
    return api('GET', `/files/stat?${q({ root, path })}`)
  }
  async function readText(root, path) {
    return readOf(await api('GET', `/files/read?${q({ root, path })}`)).text
  }

  async function prepareLink(resource) {
    if (resource.linkPromise) return resource.linkPromise
    const path = resource.path
    resource.linkPromise = api('GET', `/files/link?${q({ root: resource.root, path: resource.path })}`)
      .catch(() => ({ url: filesHref(resource.root, resource.path), kind: 'Loam link' }))
      .then((body) => { if (resource.path === path) resource.shareLink = body; schedule(); return body })
    return resource.linkPromise
  }

  async function copyLink(resource) {
    const link = resource.shareLink ?? await prepareLink(resource)
    const origin = globalThis.location?.origin ?? globalThis.location?.href ?? 'http://localhost'
    const ok = await copyText(new URL(link.url, origin).href)
    st.notice = ok ? `Link copied · ${link.kind}` : 'Couldn’t copy the link. Try again.'
    if (copyNoticeTimer !== null) timers.clear(copyNoticeTimer)
    if (ok) {
      const notice = st.notice
      copyNoticeTimer = timers.set(() => { if (st.notice === notice) { st.notice = ''; schedule() } }, 3000)
    }
    schedule()
  }

  // A row's own ⋯ menu, in place of a file's (`entry(row, {menu})`,
  // 2026-11-17): a plugin's row that is not a host file (a doc on another
  // Loam) has its own actions. `items` are `{id?, label, icon?, sub?,
  // danger?, run(row)}`; core draws them in the same sheet.
  function itemsMenu(resource, items) {
    st.notice = ''
    st.sheet = { kind: 'items', resource, name: resource.name ?? nameOf(resource.path), items: (items || []).filter(Boolean) }
    schedule()
  }

  function resourceMenu(resource, home, { openFolder = null, side = false, viewer = false, htmlActions = false, includeDelete = true } = {}) {
    let file = null
    if (st.file?.root === resource.root && st.file.path === resource.path) {
      file = st.file
      openFolder ??= st.file.openFolder
      resource.shareLink = st.file.shareLink
      resource.linkPromise = st.file.linkPromise
      // Follow a still-pending check into the menu's own view object.
      resource.linkPromise?.then((link) => { resource.shareLink = link; schedule() })
    }
    prepareLink(resource)
    st.notice = ''
    if (!st.archive?.busy) st.archive = null
    st.sheet = { kind: 'resource', resource, name: resource.name ?? nameOf(resource.path), on: home?.isShortcut(resource.root, resource.path),
      file, side, viewer: Boolean(viewer || htmlActions), includeDelete, toggle: () => home?.toggleShortcut(resource.root, resource.path, resource.kind ?? 'file') }
    st.sheet.openFolder = openFolder
    schedule()
  }

  // A shortcut stores an address, not capabilities. Ask before offering Rename;
  // even a missing shortcut must still be removable through its menu.
  async function shortcutMenu(shortcut, home) {
    if (!st.archive?.busy) st.archive = null
    const sheet = { kind: 'folder', name: shortcut.label || pathLabels(shortcut.root, shortcut.path).at(-1), on: true, toggle: () => home?.toggleShortcut(shortcut.root, shortcut.path, shortcut.kind), renameSlot: 'shortcut' }
    st.sheet = sheet
    schedule()
    try {
      const resource = await api('GET', `/files/stat?${q({ root: shortcut.root, path: shortcut.path })}`)
      if (st.sheet === sheet) { sheet.resource = resource; prepareLink(resource) }
    } catch { /* Removal remains available for a missing location. */ }
    schedule()
  }

  function beginDelete(resource) {
    if (!deleteResource || !canDeleteFile(resource)) return
    st.sheet = { kind: 'delete', resource, name: resource.name ?? nameOf(resource.path), dirty: hasFileDraft(resource), error: '', busy: false }
    schedule()
  }

  async function confirmDelete() {
    const sheet = st.sheet
    if (sheet?.kind !== 'delete' || sheet.busy) return
    sheet.busy = true
    sheet.error = ''
    schedule()
    try {
      await deleteResource(sheet.resource)
      if (st.sheet === sheet) st.sheet = null
    } catch (error) {
      sheet.error = error.message
      sheet.busy = false
    }
    schedule()
  }

  function holdSavesForDelete(resource, flight) {
    const file = st.file
    if (!sameFileAddress(file, resource)) return null
    file.deleteFlight = flight
    return {
      ready: file.inflight,
      release() {
        file.deleteFlight = null
        if (st.file === file && !file.failed && dirty()) soon(file)
      },
    }
  }

  function removeDeletedFile(resource) {
    const listing = st.listing
    const rows = listing.rows.filter(row => !sameFileAddress(row, resource))
    if (rows.length !== listing.rows.length) {
      listing.rows = rows
      if (listing.total !== null) listing.total--
    }
    // A listing already in flight can contain the removed row. Refresh from
    // the first page so a cursor from before the deletion cannot skip a row.
    if (listing.loading || listing.cursor) refreshContainingFolder(resource)
    if (sameFileAddress(st.sheet?.resource, resource)) st.sheet = null
    if (sameFileAddress(st.renaming?.resource, resource)) st.renaming = null
    if (sameFileAddress(st.file, resource)) closeFile()
    refreshRecentIfLoaded()
  }

  function refreshContainingFolder(resource) {
    if (st.root === resource.root && st.path === parentOf(resource.path)) return loadFolder(false, true)
  }

  function beginRename(resource, slot = 'row') {
    if (!capsOf(resource).rename || st.renaming?.busy) return
    if (st.file?.root === resource.root && st.file.path === resource.path) {
      if (st.file.loading) return
      slot = 'title'
    }
    st.sheet = null
    st.renaming = { resource, slot, value: resource.name, error: '', busy: false }
    schedule()
  }

  function cancelRename() {
    if (st.renaming?.busy) return
    st.renaming = null
    schedule()
  }

  function editRename(value) {
    if (!st.renaming || st.renaming.busy) return
    st.renaming.value = value
    st.renaming.error = ''
    schedule()
  }

  function applyRename(answer) {
    const movedFolder = answer?.from && answer.root === answer.from.root && parentOf(answer.path) !== parentOf(answer.from.path)
    st.listing.rows = st.listing.rows
      .map(row => renamedResource(row, answer))
      .filter(row => !(movedFolder && st.root === answer.root && row.root === answer.root && row.path === answer.path && parentOf(row.path) !== st.path))
    if (st.listing.folder) st.listing.folder = renamedResource(st.listing.folder, answer)
    const folder = renamedResource({ root: st.root, path: st.path }, answer)
    st.root = folder.root
    st.path = folder.path
    st.listing.key = `${st.root}:${st.path}`
    st.roots.shortcuts = st.roots.shortcuts.map(s => ({ ...s, resource: renamedResource(s.resource, answer) }))
    if (registeredOwner) {
      const nextOwner = renamedResource(registeredOwner, answer)
      if (nextOwner !== registeredOwner) {
        registeredOwner.root = nextOwner.root
        registeredOwner.path = nextOwner.path
      }
    }
    if (st.file) {
      const f = st.file, row = renamedResource(f.row, answer)
      if (row !== f.row) {
        const oldView = f.view, oldType = drawnTypeOf(f.row)?.type
        f.root = row.root; f.path = row.path; f.row = row; f.caps = capsOf(row)
        f.view = viewOf(row)
        f.shareLink = null; f.linkPromise = null
        prepareLink(f)
        f.owner?.renamed?.(f, answer)
        if (f.view === 'html') loadLive(f)
        if (f.view === 'pdf') {
          f.pdfUrl = null
          loadBytes(f)
        } else if ((oldView !== f.view || oldType !== drawnTypeOf(row)?.type) && f.view === 'image') {
          if (f.blobUrl) urls?.revokeObjectURL?.(f.blobUrl)
          f.blobUrl = null
          loadBytes(f)
        }
        else if (['image', 'pdf', 'audio', 'video', 'other'].includes(oldView) && ['text', 'markdown', 'html'].includes(f.view)) openFile(f.root, f.path, row)
      }
    }
    schedule()
  }

  function focusRename() {
    const s = st.renaming
    if (!s?.field?.isConnected || s.focused) return
    s.focused = true
    s.field.focus()
    const end = !isFolder(s.resource) && s.resource.name.lastIndexOf('.') > 0 ? s.resource.name.lastIndexOf('.') : s.resource.name.length
    s.field.setSelectionRange?.(0, end)
  }

  async function rename() {
    const s = st.renaming
    if (!s || s.busy) return
    const name = renameName(s.resource, s.value)
    if (name === s.resource.name) return cancelRename()
    s.busy = true
    s.error = ''
    // Settle an already-started save before changing the path. New edits keep
    // their draft and timer, and save at the new address after rename lands.
    const file = st.file?.root === s.resource.root && (st.file.path === s.resource.path || (isFolder(s.resource) && st.file.path.startsWith(`${s.resource.path}/`))) ? st.file : null
    const ownerHold = file?.owner?.holdRename?.() ?? null
    let finishRename
    if (file) {
      file.renaming = true
      file.renameFlight = new Promise(resolve => { finishRename = resolve })
    }
    schedule()
    try {
      if (file?.inflight && file.saving) await file.inflight
      if (ownerHold?.ready) await ownerHold.ready
      const answer = await api('POST', '/files/rename', { root: s.resource.root, path: s.resource.path, name })
      if (!isRow(answer) || !answer.from) throw new Error('The host did not return the renamed location.')
      const offered = st.roots.shortcuts
      applyRename(answer)
      await onRename?.(answer, offered)
      registry.emit('file.renamed', answer)
      refreshRecentIfLoaded()
      if (st.renaming === s) st.renaming = null
    } catch (err) {
      s.error = err.message
    } finally {
      s.busy = false
      if (file) {
        file.renaming = false
        finishRename()
      }
      ownerHold?.release?.()
      if (file && st.file === file && !ownerHold && dirty()) soon(file)
      schedule()
    }
  }

  function beginMove(resource) {
    if (!capsOf(resource).rename || isFolder(resource)) return
    const sheet = { kind: 'move', resource, name: resource.name ?? nameOf(resource.path),
      folder: parentOf(resource.path), folders: [], loading: true, busy: false, error: '' }
    st.sheet = sheet
    schedule()
    browseMove(sheet.folder)
  }

  async function browseMove(folder) {
    const s = st.sheet
    if (s?.kind !== 'move' || s.busy) return
    s.folder = folder
    s.loading = true
    s.error = ''
    schedule()
    try {
      const body = await api('GET', `/files/list?${q({ root: s.resource.root, path: folder, limit: PAGE })}`)
      if (st.sheet !== s || s.folder !== folder) return
      s.folders = rowsOf(body).filter(r => isFolder(r) && capsOf(r).create)
      s.loading = false
    } catch (err) {
      if (st.sheet !== s || s.folder !== folder) return
      s.loading = false
      s.error = err.message
    }
    schedule()
  }

  async function confirmMove() {
    const s = st.sheet
    if (s?.kind !== 'move' || s.busy) return
    const to = joinPath(s.folder, s.resource.name ?? nameOf(s.resource.path))
    if (to === s.resource.path) { st.sheet = null; schedule(); return }
    s.busy = true
    s.error = ''
    const file = sameFileAddress(st.file, s.resource) ? st.file : null
    const ownerHold = file?.owner?.holdRename?.() ?? null
    let finishMove
    if (file) {
      file.renaming = true
      file.renameFlight = new Promise(resolve => { finishMove = resolve })
    }
    schedule()
    try {
      if (file?.inflight && file.saving) await file.inflight
      if (ownerHold?.ready) await ownerHold.ready
      const answer = await api('POST', '/files/rename', { root: s.resource.root, path: s.resource.path, to })
      if (!isRow(answer) || !answer.from) throw new Error('The host did not return the moved location.')
      const offered = st.roots.shortcuts
      applyRename(answer)
      await onRename?.(answer, offered)
      registry.emit('file.renamed', answer)
      if (st.sheet === s) st.sheet = null
    } catch (err) {
      s.error = err.message
    } finally {
      s.busy = false
      if (file) {
        file.renaming = false
        finishMove()
      }
      ownerHold?.release?.()
      if (file && st.file === file && !ownerHold && dirty()) soon(file)
      schedule()
    }
  }

  // An image or a PDF, drawn from its bytes: fetched by this page (with its
  // own credentials, so the download's `attachment` header is beside the
  // point), checked to be the type its name says by its first bytes, and shown
  // from an object URL of that one type. Anything else is offered as a
  // download and never drawn.
  async function loadBytes(file) {
    const want = drawnTypeOf(file.row)
    const done = (error) => {
      file.blobError = error
      file.loading = false
      schedule()
    }
    if (!want || !file.caps.download) return done('')
    if (file.view === 'pdf') {
      const href = pdfHref(file.root, file.path)
      try {
        const res = await fetchBytes(`${href}&check=1`)
        if (st.file !== file) return
        if (res.status === 415) return done('This file is not a valid PDF, so it is not shown.')
        if (!res.ok) return done(`The host would not send this file (${res.status}).`)
        file.pdfUrl = href
        done('')
      } catch (err) {
        if (st.file !== file) return
        done(err.message)
      }
      return
    }
    try {
      const res = await fetchBytes(downloadHref(file.root, file.path))
      if (st.file !== file) return
      if (!res.ok) return done(`The host would not send this file (${res.status}).`)
      const buf = await res.arrayBuffer()
      if (st.file !== file) return
      if (!bytesAre(want, buf)) return done('This file is not the picture its name says, so it is not drawn.')
      file.blobUrl = urls.createObjectURL(new Blob([buf], { type: want.type }))
      done('')
    } catch (err) {
      if (st.file !== file) return
      done(err.message)
    }
  }

  // An edit, and the save it will make once typing pauses. A file waiting on
  // the person's answer to a conflict saves nothing until they give it.
  function edit(text) {
    const file = st.file
    if (file?.owner?.edit) return file.owner.edit(text)
    if (!file || (file.view === 'html' && !file.textLoaded)) return
    file.draft = text
    file.flash = ''
    file.failed = false
    file.schedule = null
    soon(file)
    schedule()
  }

  function soon(file, ms = AUTOSAVE_MS) {
    if (file.timer) timers.clear(file.timer)
    file.timer = null
    if (!file.caps.write || file.conflict || file.renaming || file.deleteFlight || !dirty()) return
    file.timer = timers.set(() => {
      file.timer = null
      if (st.file === file) save()
    }, ms)
  }

  // A task ticked in the preview is an edit of its own line, saved at once.
  // A note that has changed under the tick is read again rather than guessed
  // at.
  function tick(n, checked) {
    const file = st.file
    if (!file || !file.caps.write || file.conflict) return
    const next = toggleTask(file.draft ?? file.text, n, checked)
    if (next === null) {
      st.notice = 'That task has moved since this note was drawn. Try again.'
      schedule()
      return
    }
    file.draft = next
    file.flash = ''
    schedule()
    save()
  }

  // Save, naming the revision the edit was made against. The host answers
  // what it stored — which may differ from what was sent, because the host
  // stamps provenance — and that is what the page then holds, and its
  // revision is the next save's base. A `409` is somebody else's save in
  // between: nothing is lost, and the person chooses.
  //
  // `over` is the one way to save over a newer version, and it is only ever
  // the `current_revision` the host named in its `409`, after the person has
  // confirmed it. If the file moves again, that save is refused too.
  async function save({ over = null } = {}) {
    const file = st.file
    if (file?.deleteFlight) return file.deleteFlight.then(() => st.file === file ? save({ over }) : undefined)
    if (file?.owner?.save) return file.owner.save()
    if (!file || !file.caps.write || (file.view === 'html' && !file.textLoaded)) return
    if (file.renaming) return file.renameFlight.then(() => st.file === file ? save({ over }) : undefined)
    if (file.timer) timers.clear(file.timer)
    file.timer = null
    // One save at a time; a save asked for during one is made when it lands.
    if (file.saving) {
      file.again = true
      return file.inflight
    }
    const text = file.draft ?? file.text
    let done
    file.inflight = new Promise((r) => (done = r))
    file.saving = true
    file.flash = ''
    file.failed = false
    schedule()
    try {
      const storedText = file.projection ? file.projection.write(file.rawText, text) : text
      if (typeof storedText !== 'string') throw new Error('The editor could not prepare this file for saving.')
      const got = readOf(await api('PUT', '/files/text', { root: file.root, path: file.path, text: storedText, base_revision: over ?? file.revision }))
      if (st.file !== file) return done()
      // What the host stored — not what was sent — is what the page holds and
      // what the field shows. Anything typed while the save was in flight is a
      // newer edit and stays on top of it.
      file.rawText = got.text
      const stored = file.projection?.show(got.text) ?? got.text
      file.text = stored
      file.saved = stored
      if (file.draft === text) file.draft = stored
      file.revision = got.revision ?? file.revision
      if (got.row) {
        file.row = got.row
        file.caps = capsOf(got.row)
        relist(got.row)
      }
      file.conflict = null
      file.schedule = got.schedule
      file.flash = got.provenance ? 'Saved · the host stamped it' : 'Saved'
      registry.emit('file.changed', { root: file.root, path: file.path, revision: file.revision })
      refreshRecentIfLoaded()
    } catch (err) {
      if (st.file !== file) return done()
      if (err.status === 409) {
        file.conflict = { current: typeof err.body?.current_revision === 'string' ? err.body.current_revision : null, message: err.message, confirming: false }
      } else {
        file.flash = err.message
        file.failed = true
      }
    }
    file.saving = false
    // Keystrokes made while the save was away are the next save, now if one
    // was asked for and after the usual pause if not.
    const again = file.again
    file.again = false
    if (!file.conflict && !file.failed && dirty()) soon(file, again ? 0 : AUTOSAVE_MS)
    schedule()
    done()
  }

  function askOverwrite(yes = true) {
    if (!st.file?.conflict) return
    st.file.conflict.confirming = yes
    schedule()
  }

  // The other side of a conflict: throw this edit away and read what is
  // there. The button says so in its own words.
  function reload() {
    const f = st.file
    if (!f) return
    openFile(f.root, f.path, f.row)
  }

  function setMode(mode) {
    if (!st.file) return
    if (mode === 'edit' && st.file.view === 'html' && !st.file.textLoaded) loadText(st.file)
    else if (mode === 'edit' && st.file.draft === null) st.file.draft = st.file.text
    st.file.mode = mode
    schedule()
  }

  async function create(what, name) {
    const s = st.sheet
    if (!validName(name)) {
      st.sheet = { ...s, error: 'A name, without slashes.' }
      schedule()
      return
    }
    const path = joinPath(st.path, name.trim())
    st.sheet = { ...s, busy: true, error: '' }
    schedule()
    try {
      const body = await api('POST', what === 'folder' ? '/files/folder' : '/files/file', what === 'folder' ? { root: st.root, path } : { root: st.root, path, text: '' })
      st.sheet = null
      await loadFolder()
      const made = isRow(body) ? body : isRow(readOf(body).row) ? readOf(body).row : null
      if (what !== 'folder') onResolveTo?.(made?.root ?? st.root, made?.path ?? path, true, made)
    } catch (err) {
      st.sheet = { ...s, busy: false, error: err.message }
    }
    schedule()
  }

  // The home's two actions. Today's daily note opens, made empty first if it is
  // not there; a new inbox note is made and opened, under the next free name if
  // the minute's is taken. A refusal is the host's sentence on the home.
  async function openDaily(folder, now = new Date()) {
    const path = dailyNotePath(folder, now)
    st.notice = ''
    try {
      const row = await api('GET', `/files/stat?${q({ root: 'vault', path })}`)
      onResolveTo?.('vault', path, true, isRow(row) ? row : null)
    } catch (err) {
      if (err.status !== 404) return homeRefusal(err)
      await makeNote(path)
    }
  }

  async function newInbox(folder, now = new Date()) {
    st.notice = ''
    for (let n = 0; n < 5; n++) {
      const made = await makeNote(inboxNotePath(folder, now, n), { quietConflict: true })
      if (made !== 'taken') return
    }
    homeRefusal(new Error('Every name for a note this minute is taken. Try again in a minute.'))
  }

  async function ensureVaultFolder(folderPath) {
    const segs = splitPath(folderPath)
    let cur = ''
    for (const seg of segs) {
      cur = cur ? `${cur}/${seg}` : seg
      try {
        await api('POST', '/files/folder', { root: 'vault', path: cur })
      } catch (err) {
        if (err.status !== 409) throw err
      }
    }
  }

  async function makeNote(path, { quietConflict = false } = {}) {
    try {
      const body = await api('POST', '/files/file', { root: 'vault', path, text: '' })
      const made = isRow(body) ? body : readOf(body).row
      refreshRecentIfLoaded()
      onResolveTo?.(made?.root ?? 'vault', made?.path ?? path, true, made)
      return 'made'
    } catch (err) {
      if (err.status === 404 && parentOf(path)) {
        try {
          await ensureVaultFolder(parentOf(path))
          const body = await api('POST', '/files/file', { root: 'vault', path, text: '' })
          const made = isRow(body) ? body : readOf(body).row
          refreshRecentIfLoaded()
          onResolveTo?.(made?.root ?? 'vault', made?.path ?? path, true, made)
          return 'made'
        } catch (retryErr) {
          if (quietConflict && retryErr.status === 409) return 'taken'
          homeRefusal(retryErr)
          return 'refused'
        }
      }
      if (quietConflict && err.status === 409) return 'taken'
      homeRefusal(err)
      return 'refused'
    }
  }

  function homeRefusal(err) {
    st.notice = err.message || 'The host would not make that note.'
    schedule()
  }

  // What an upload may be, as the host answers it on `/api/limits`. Until it
  // answers nothing is refused here: the host refuses for itself, in its own
  // words, and this only saves a phone from sending bytes that would be.
  function setUploadLimits(limits) {
    const max = limits?.files_upload_max_bytes
    const types = limits?.files_upload_extensions
    const rMax = limits?.resumable_upload_max_bytes
    const rChunk = limits?.resumable_upload_chunk_bytes
    const largeThr = limits?.large_file_threshold_bytes
    st.upload = {
      max: Number.isFinite(max) && max > 0 ? max : null,
      types: Array.isArray(types) ? types.map(extWord).filter(Boolean) : null,
      resumableMax: Number.isFinite(rMax) && rMax > 0 ? rMax : null,
      resumableChunk: Number.isFinite(rChunk) && rChunk > 0 ? rChunk : null,
      largeThreshold: Number.isFinite(largeThr) && largeThr > 0 ? largeThr : null,
    }
    schedule()
  }

  // Upload what the chooser gave into the folder on screen. Small files use the
  // single-shot multipart route; files over the single-shot cap use resumable
  // chunked uploads automatically (landing in Large files when over 50 MiB).
  function upload(chosen) {
    const list = [...(chosen ?? [])]
    if (!st.root || list.length === 0) return
    const singleCap = st.upload.max || 10 * 1024 * 1024
    const sheet = {
      kind: 'upload',
      root: st.root,
      folder: st.path,
      turn: st.turn,
      items: list.map((file) => {
        const resumable = Boolean(st.upload.resumableMax) && Number.isFinite(file.size) && file.size > singleCap
        const relocated = Boolean(resumable && st.root === 'vault' && st.upload.largeThreshold && file.size > st.upload.largeThreshold)
        return {
          id: ++uploads,
          file,
          name: file.name,
          size: file.size,
          state: 'pending',
          loaded: 0,
          total: file.size,
          error: '',
          retry: false,
          row: null,
          resumable,
          relocated,
          rate: 0,
          eta: null,
          statusNote: '',
          uploadId: null,
          handle: null,
        }
      }),
    }
    st.sheet = sheet
    if (sheet.items.some((i) => i.resumable)) st.activeUploadSheet = sheet
    schedule()
    return Promise.all(sheet.items.map((item) => sendUpload(sheet, item)))
  }

  async function sendUpload(sheet, item, { resumeId = null } = {}) {
    const refusal = uploadRefusal(item, st.upload)
    if (refusal) {
      Object.assign(item, { state: 'failed', error: refusal, retry: false })
      return settled(sheet)
    }
    Object.assign(item, { state: 'uploading', loaded: item.loaded || 0, error: '', retry: false, statusNote: '' })
    schedule()
    if (item.resumable) {
      try {
        const handle = startResumableUpload({
          file: item.file,
          name: item.name,
          target: 'files',
          root: sheet.root,
          folder: sheet.folder,
          resumeId,
          chunkBytes: st.upload.resumableChunk ?? undefined,
          onProgress: (p) => {
            if (item.state === 'cancelled') return
            if (p.id) item.uploadId = p.id
            item.loaded = Number.isFinite(p.loaded) ? p.loaded : item.loaded
            item.rate = p.rate ?? 0
            item.eta = p.eta ?? null
            item.relocated = Boolean(p.relocated ?? item.relocated)
            item.state = p.status === 'reconnecting' ? 'reconnecting' : 'uploading'
            item.statusNote = p.message || ''
            schedule()
          },
        })
        item.handle = handle
        const finished = await handle.promise
        item.handle = null
        const row = finished?.result
        if (!isRow(row)) throw Object.assign(new Error('The host answered, but not with the file it stored.'), { status: 502 })
        Object.assign(item, { state: 'done', row, loaded: item.total, relocated: Boolean(row.relocated ?? item.relocated), statusNote: '' })
        if (row.root === 'large') loadRoots()
      } catch (err) {
        item.handle = null
        if (err?.aborted || item.state === 'cancelled') {
          Object.assign(item, { state: 'cancelled', error: '', retry: false })
        } else {
          const status = err?.status
          Object.assign(item, {
            state: 'failed',
            error: err?.message || 'The upload failed.',
            retry: !(status >= 400 && status < 500) || status === 408 || status === 429 || status === 507,
          })
        }
      }
      return settled(sheet)
    }
    const form = new FormData()
    form.append('file', item.file, item.name)
    try {
      const body = await sendForm(`/api/files/upload?root=${encodeURIComponent(sheet.root)}&path=${encodeURIComponent(sheet.folder)}`, form, (loaded, total) => {
        item.loaded = loaded
        item.total = total
        schedule()
      })
      // The host's row: where the file landed and under what name, which is
      // not the chosen one when that name was taken.
      if (!isRow(body)) throw Object.assign(new Error('The host answered, but not with the file it stored.'), { status: 502 })
      Object.assign(item, { state: 'done', row: body })
    } catch (err) {
      // A refusal of these bytes is the same refusal the second time; a host
      // that could not be reached, or failed, may not be.
      const status = err?.status
      Object.assign(item, { state: 'failed', error: err?.message || 'The upload failed.', retry: !(status >= 400 && status < 500) || status === 408 || status === 429 })
    }
    return settled(sheet)
  }

  function retryUpload(item) {
    const sheet = st.sheet?.kind === 'upload' ? st.sheet : st.activeUploadSheet
    if (!sheet || !sheet.items.includes(item) || item.state !== 'failed' || !item.retry) return
    return sendUpload(sheet, item, { resumeId: item.uploadId ?? null })
  }

  function cancelUploadItem(item) {
    const sheet = st.sheet?.kind === 'upload' ? st.sheet : st.activeUploadSheet
    if (!item) return
    item.state = 'cancelled'
    item.handle?.cancel?.()
    item.handle = null
    if (sheet) settled(sheet)
    else schedule()
  }

  function reopenUploadSheet() {
    if (!st.activeUploadSheet) return
    st.sheet = st.activeUploadSheet
    schedule()
  }

  function hasActiveUploads() {
    return Boolean(st.activeUploadSheet?.items?.some((i) => i.state === 'pending' || i.state === 'uploading' || i.state === 'reconnecting'))
  }

  async function reconcileFilesUploads() {
    const { active, completed } = await reconcileUploads()
    let refresh = false
    for (const done of completed) {
      if (done.target !== 'files') continue
      refresh = true
      if (done.result?.root === 'large') loadRoots()
    }
    st.interruptedUploads = active.filter((rec) => rec.target === 'files')
    if (refresh && st.root) loadFolder()
    schedule()
  }

  function resumeInterruptedUpload(rec, file) {
    if (!rec || !file) return
    if (Number.isFinite(rec.size) && file.size !== rec.size) {
      st.notice = `That file is ${file.name} (${formatBytes(file.size)}). Pick ${rec.filename} (${formatBytes(rec.size)}) to resume where you left off.`
      schedule()
      return
    }
    st.notice = ''
    st.interruptedUploads = st.interruptedUploads.filter((r) => r.id !== rec.id)
    const root = rec.root || 'vault'
    const folder = rec.folder || ''
    const item = {
      id: ++uploads,
      file,
      name: rec.filename || file.name,
      size: file.size,
      state: 'pending',
      loaded: Number.isFinite(rec.offset) ? rec.offset : 0,
      total: file.size,
      error: '',
      retry: false,
      row: null,
      resumable: true,
      relocated: Boolean(rec.relocated),
      rate: 0,
      eta: null,
      statusNote: '',
      uploadId: rec.id,
      handle: null,
    }
    const sheet = { kind: 'upload', root, folder, turn: st.turn, items: [item] }
    st.sheet = sheet
    st.activeUploadSheet = sheet
    schedule()
    return sendUpload(sheet, item, { resumeId: rec.id })
  }

  async function cancelInterruptedUpload(rec) {
    if (!rec?.id) return
    st.interruptedUploads = st.interruptedUploads.filter((r) => r.id !== rec.id)
    schedule()
    await cancelServerUpload(rec.id)
  }

  // Once every file has an answer: the folder chosen into is read again if it
  // is still on screen. Single small uploads auto-open as before; resumable
  // uploads stay on the sheet so the person sees the clear "It’s here" state.
  function settled(sheet) {
    if (sheet.items.some((i) => i.state === 'pending' || i.state === 'uploading' || i.state === 'reconnecting')) return schedule()
    if (st.activeUploadSheet === sheet) st.activeUploadSheet = null
    const here = st.root === sheet.root && st.path === sheet.folder
    const landedHere = sheet.items.some((i) => i.state === 'done' && i.row?.root === st.root && parentOf(i.row?.path ?? '') === st.path)
    if ((here || landedHere) && sheet.items.some((i) => i.state === 'done')) loadFolder()
    const onlyItem = sheet.items.length === 1 && sheet.items[0].state === 'done' ? sheet.items[0] : null
    const only = onlyItem && !onlyItem.resumable ? onlyItem.row : null
    if (only && here && st.sheet === sheet && st.turn === sheet.turn) {
      st.sheet = null
      onResolveTo?.(only.root, only.path, true, only)
    }
    schedule()
  }

  // An uploaded file, opened from the sheet that lists it.
  function openUploaded(item) {
    if (item?.state !== 'done') return
    st.sheet = null
    onResolveTo?.(item.row.root, item.row.path, true, item.row)
    schedule()
  }

  let revealed = null
  function revealOpen(root = document) {
    const f = st.file
    const key = f ? `${st.root ?? ''}:${st.path ?? ''}|${f.root}:${f.path}` : null
    const folder = [...(root?.querySelectorAll?.('.fs-folder') ?? [])].find((n) => !n.closest?.('.side-pane') && !n.closest?.('.away'))
    const row = key && folder ? (folder.querySelector('.fs-entry.on') ?? folder.querySelector('.setrow.on')) : null
    if (!row?.isConnected) { revealed = null; return }
    if (revealed?.key === key && revealed.row === row) return
    revealed = { key, row }
    row.scrollIntoView?.({ block: 'nearest' })
  }

  async function downloadArchive(root, path = '') {
    if (st.archive?.busy) return { ok: false, error: 'A download is already being prepared.' }
    const cleanPath = String(path ?? '').replace(/^\/+|\/+$/g, '')
    const key = `${root}:${cleanPath}`
    st.archive = { key, root, path: cleanPath, busy: true, error: '', status: '' }
    schedule()
    const href = archiveHref(root, cleanPath)
    try {
      const res = await fetchBytes(`${href}&check=1`)
      let parsed = null
      try { parsed = await res.json() } catch {}
      if (!res.ok) {
        const message = typeof parsed?.error === 'string' && parsed.error
          ? parsed.error
          : res.status === 401 || res.status === 403
            ? 'Sign in as the owner to download an archive.'
            : 'Couldn’t prepare the download. Try again.'
        st.archive = { key, root, path: cleanPath, busy: false, error: message, status: '' }
        schedule()
        return { ok: false, error: message }
      }
      const filename = typeof parsed?.filename === 'string' && parsed.filename ? parsed.filename : archiveFilename(root, cleanPath)
      triggerDownload(href, filename)
      st.archive = { key, root, path: cleanPath, busy: false, error: '', status: `Download started (${filename}).` }
      schedule()
      return { ok: true, filename }
    } catch {
      const message = 'Couldn’t reach the server to prepare the download. Try again.'
      st.archive = { key, root, path: cleanPath, busy: false, error: message, status: '' }
      schedule()
      return { ok: false, error: message }
    }
  }

  const controller = { registry, st, schedule, panelPref, pluginRoot, pathLabels, itemsMenu, stat, readText, ago: when, beginRename, cancelRename, editRename, rename, applyRename, focusRename, beginMove, browseMove, confirmMove, canDeleteFile, beginDelete, confirmDelete, holdSavesForDelete, removeDeletedFile, refreshContainingFolder, revealOpen, shortcutMenu, openShortcut, loadLive, copyLink, resourceMenu, downloadArchive, loadRoots, loadRecent, setRecentWho, showMoreRecent, toggleRecentGroup, togglePinsExpanded, loadFolder, show, openFile, closeFile, edit, save, tick, askOverwrite, reload, setMode, create, dirty, guard, own, resumeOwner, q, setUploadLimits, upload, retryUpload, cancelUploadItem, reopenUploadSheet, hasActiveUploads, reconcileFilesUploads, resumeInterruptedUpload, cancelInterruptedUpload, openUploaded, openDaily, newInbox }
  controller.renameField = (resource = st.file?.row, { slot = 'title', compact = false, live = false } = {}) => renameField(controller, resource, slot, { compact, live })
  controller.hostPanels = (file = st.file, options = {}) => hostFilePanels(controller, file, options)
  return controller
}

function triggerBrowserDownload(href, filename) {
  const doc = globalThis.document
  if (!doc?.createElement) return
  const link = doc.createElement('a')
  link.href = href
  link.download = filename
  link.style.display = 'none'
  doc.body?.append(link)
  link.click()
  globalThis.setTimeout?.(() => link.remove(), 1000)
}

function extWord(e) {
  return String(e ?? '').trim().replace(/^\./, '').toLowerCase()
}

// Why a chosen file will not be taken, before a byte moves; `''` when it may
// go. Only on the host's own numbers — with none, nothing is refused here.
export function uploadRefusal(item, limits) {
  const cap = limits?.resumableMax ?? limits?.max
  if (cap && item.size > cap) return `${item.name} is ${bytes(item.size)}; an upload is at most ${bytes(cap)}.`
  if (limits?.types && !limits.types.includes(extOf(item.name))) return `${item.name} is not a type Files takes.`
  return ''
}

// What the chooser offers: the host's extensions, or anything until it says.
export function uploadAccept(limits) {
  return limits?.types?.length ? limits.types.map((t) => `.${t}`).join(',') : ''
}

// The bytes on the wire without progress, for a page with no
// `XMLHttpRequest`. Its errors carry the host's sentence and status.
async function fetchForm(href, form) {
  const res = await fetch(href, { method: 'POST', body: form, credentials: 'same-origin' })
  let parsed = null
  try {
    parsed = await res.json()
  } catch {}
  if (!res.ok) throw Object.assign(new Error(typeof parsed?.error === 'string' ? parsed.error : `The upload was refused (${res.status}).`), { status: res.status })
  return parsed
}

// ------------------------------------------------------------ the drawing

function renamingHere(files, resource, slot) {
  const s = files.st.renaming
  return s && s.slot === slot && s.resource.root === resource?.root && s.resource.path === resource.path
}

function renameField(files, resource, slot, { compact = false, live = false } = {}) {
  if (!renamingHere(files, resource, slot)) return null
  const s = files.st.renaming
  s.claimed = true
  if (!s.form) {
    s.field = h('input', {
      class: 'fs-rename-input', type: 'text', value: s.value, autocomplete: 'off', spellcheck: 'false',
      'aria-label': `Rename ${s.resource.name}`, 'aria-describedby': 'fs-rename-help fs-rename-error',
      oninput: e => files.editRename(e.target.value),
      onblur: () => { if (files.st.renaming === s && !s.error) files.rename() },
      onkeydown: e => {
        if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); files.cancelRename() }
        if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); e.stopPropagation(); files.rename() }
      },
    })
    s.saveBtn = h('button', { class: 'iconbtn content-mark', type: 'button', title: 'Save name', 'aria-label': 'Save name', onmousedown: e => e.preventDefault(), onclick: () => files.rename() }, icon.check(18))
    s.cancelBtn = h('button', { class: 'iconbtn content-mark', type: 'button', title: 'Cancel rename', 'aria-label': 'Cancel rename', onmousedown: e => e.preventDefault(), onclick: () => files.cancelRename() }, icon.close(18))
    s.help = h('div', { class: 'fs-rename-help', id: 'fs-rename-help' })
    s.errorNode = h('div', { class: 'fs-rename-error', id: 'fs-rename-error', role: 'status', 'aria-live': 'polite' })
    s.form = h('div', { class: `fs-rename-form fs-rename-${slot}`, key: `rename:${resource.root}:${resource.path}` },
      h('div', { class: 'fs-rename-line' }, s.field, s.saveBtn, s.cancelBtn),
      s.help,
      s.errorNode)
  }
  if (s.field.value !== s.value) s.field.value = s.value
  s.field.readOnly = s.busy
  s.field.setAttribute('aria-invalid', s.error ? 'true' : 'false')
  s.saveBtn.disabled = s.busy
  s.cancelBtn.disabled = s.busy
  s.help.textContent = s.busy ? 'Renaming…' : 'Enter to save · Esc to cancel'
  s.errorNode.textContent = s.error
  if (s.error) {
    const ask = askAgentButton({ message: s.error, surface: 'files-rename', page: 'Files', action: `Renaming "${resource.name}"`, inThread: false, variant: 'inline', compact: true })
    if (ask) s.errorNode.append(document.createTextNode(' '), ask)
  }
  s.form.setAttribute('aria-busy', String(s.busy))
  s.form.className = `fs-rename-form fs-rename-${slot}${compact ? ' fs-rename-compact' : ''}`
  return live ? s.form : kept(s.form)
}

function renameTitle(files, resource, label, className, slot = 'title') {
  return renameField(files, resource, slot) ?? (capsOf(resource).rename
    ? h('button', { class: `${className} fs-rename-start`, type: 'button', title: `Rename ${resource.name}`, 'aria-label': `Rename ${resource.name}`, disabled: files.st.file?.loading && files.st.file.row === resource, onclick: () => files.beginRename(resource, slot) }, h('span', { text: label }), icon.pencil(14))
    : h('div', { class: className, text: label }))
}

function rowButton(row, { on, onclick, key, meta = null, badge = null, trail = null }) {
  const folder = isFolder(row)
  // A plugin root's row may be named by a title; its type is its path's.
  const tile = tileOf(typeof row.root === 'string' && row.root.startsWith('@') ? row.path : row.name)
  return h(
    'button',
    { class: `setrow${on ? ' on' : ''}`, key, 'aria-current': on ? 'page' : null, onclick },
    folder
      ? h('div', { class: 'icon-tile fs-foldertile' }, icon.folder(18), badge)
      : h('div', { class: 'icon-tile', style: { background: tile.bg, color: tile.fg } }, icon.file(14), h('span', { text: tile.label }), badge),
    h('div', { class: 'fs-words' }, h('div', { class: 'fs-name', text: row.name }), typeof meta === 'string' || meta === null ? h('div', { class: 'fs-meta', text: meta ?? metaOf(row) }) : h('div', { class: 'fs-meta' }, meta)),
    trail,
    folder ? icon.chevronRight(10) : null,
  )
}

function openFileMarks(files, go) {
  const open = files.st.file ? `${files.st.file.root}:${files.st.file.path}` : null
  const side = go.side?.()?.visible() && go.side().st.side?.kind === 'file' ? go.side().st.side : null
  const sideKey = side ? `${side.root}:${side.path}` : null
  return (root, path, file = true) => {
    if (!file) return { isMain: false, isSide: false }
    const key = `${root}:${path}`
    const isMain = open === key
    return { isMain, isSide: !isMain && sideKey === key }
  }
}

// One entry of a listing: the row, its open-beside affordance, the mark when
// it is open beside, and its ⋯ menu. A folder's listing and a plugin's root
// (`files.root`'s `entry(row, extras)`) both draw it, so a plugin's list is
// the same row as everywhere else in Files and cannot drift from it
// (2026-11-17). A plugin adds only what `extras` carries: `meta` (the second
// line, text or nodes; default size and age), `badge` (a node on the tile's
// corner), `trail` (nodes after the words), `onopen(row)` (before it opens),
// `className` (on the entry).
export function fileEntry(files, row, { go, home = null, meta = null, badge = null, trail = null, onopen = null, className = '', marksFor = null, menu = null } = {}) {
  const side = go.side?.()
  const file = !isFolder(row)
  const item = { kind: 'file', root: row.root, path: row.path, row }
  // In a plugin's list (not the row's own folder), its ⋯ menu also goes to
  // the folder the file is in, one step away (2026-11-17).
  const inList = Boolean(listOf(files.st.root))
  const { isMain, isSide } = (marksFor ?? openFileMarks(files, go))(row.root, row.path, file)
  return h('div', { class: `fs-entry${isMain ? ' on' : ''}${isSide ? ' in-side' : ''}${className ? ` ${className}` : ''}`, key: `entry:${row.root}:${row.path}` }, renameField(files, row, 'row') ?? rowButton(row, {
    on: isMain,
    key: `row:${row.root}:${row.path}`,
    meta, badge, trail,
    onclick: (event) => {
      onopen?.(row)
      if (event?.altKey && side?.available() && file) side.openSide(item)
      else go(row.root, row.path, { isFile: file, row })
    },
  }), file && side?.available() ? h('span', { class: 'row-side-action' }, side.affordance(item)) : null,
  isSide ? h('span', { class: 'row-side-mark', title: 'Open in side panel', 'aria-label': 'Open in side panel' }, icon.panelRight(13)) : null,
  renamingHere(files, row, 'row') ? null : h('button', { class: 'iconbtn content-mark fs-rowmenu', title: `Actions for ${row.name}`, 'aria-label': `Actions for ${row.name}`, onclick: () => (menu ? files.itemsMenu(row, menu()) : files.resourceMenu(row, home, { openFolder: inList ? () => go(row.root, parentOf(row.path)) : null })) }, icon.dots(18)))
}

// A plugin's root hands its rows a `go` that opens a file as from that list
// (`list`), so the list column stays on it; folders and the rest go as
// asked. The wrapper keeps `go`'s own properties (`side`, `redraw`).
function fromList(go, list) {
  const from = (root, path, opts = {}) => go(root, path, opts?.isFile ? { list, ...opts } : opts)
  return Object.assign(from, go)
}

const PIN_PREVIEW_CAP = 4

function displayFileName(name) {
  return String(name ?? '').replace(/\.(?:md|markdown)$/i, '')
}

function recentWhen(iso, day, now = Date.now()) {
  const t = Date.parse(iso ?? '')
  if (!Number.isFinite(t)) return ''
  if (day === 'Today') {
    const s = Math.max(0, (now - t) / 1000)
    if (s < 60) return 'Now'
    if (s < 3600) return `${Math.floor(s / 60)}m`
    return `${Math.max(1, Math.floor(s / 3600))}h`
  }
  return formatTime(t)
}

function recentAvatar(author, home, size = 30) {
  if (author?.kind === 'agent') {
    const look = home?.agentLook ? home.agentLook(author.id) : { agentId: author.id, initial: (author.name || author.id || '?').charAt(0).toUpperCase(), color: 'var(--latte-espresso)', ink: 'var(--latte-espresso-ink)', shape: '50%' }
    return blob(look, { size, font: Math.round(size * 0.42), className: 'fs-recent-av', inline: true, decorative: false })
  }
  return h('span', {
    class: `fs-av-you${size <= 20 ? ' small' : ''}`,
    style: { width: `${size}px`, height: `${size}px`, fontSize: `${Math.round(size * 0.42)}px` },
    title: 'You',
    'aria-hidden': 'true',
    text: ownerInitial(),
  })
}

export function formatFolderPath(folder) {
  if (!folder) return 'Your files'
  return folder.split('/').filter(Boolean).join(' › ')
}

export function shortFolderPath(folder) {
  if (!folder) return 'Your files'
  const parts = folder.split('/').filter(Boolean)
  if (parts.length <= 2) return parts.join(' › ')
  return parts.slice(-2).join(' › ')
}

// Pinned files and folders: always shown on the Files home, with a calm empty
// state when nothing is pinned yet. Shows the first 4 pins and a "Show all N"
// toggle when there are more.
function homePinned(files, home, go) {
  const list = home?.shortcuts ?? fileShortcuts(null, files.st.roots.shortcuts)
  const marksFor = openFileMarks(files, go)
  const expanded = Boolean(files.st.pinsExpanded)
  const visible = expanded ? list : list.slice(0, PIN_PREVIEW_CAP)
  return h(
    'section',
    { class: 'fs-section fs-pinned', key: 'fs:pinned', 'aria-label': 'Pinned' },
    h(
      'div',
      { class: 'fs-section-head' },
      h('h2', { class: 'kicker fs-kicker', text: 'Pinned' }),
      list.length > PIN_PREVIEW_CAP
        ? h('button', {
            class: 'fs-section-action fs-pins-more',
            type: 'button',
            onclick: () => files.togglePinsExpanded(),
            text: expanded ? 'Show fewer' : `Show all ${list.length}`,
          })
        : null,
    ),
    list.length === 0
      ? h(
          'div',
          { class: 'fs-pinned-empty', key: 'fs:pinned:empty' },
          h('span', { class: 'fs-pinned-empty-icon', 'aria-hidden': 'true' }, icon.pin(16)),
          h(
            'div',
            { class: 'fs-pinned-empty-text' },
            h('div', { class: 'fs-pinned-empty-title', text: 'Nothing pinned yet' }),
            h('p', { class: 'fs-noshort', text: 'Open any file or folder’s ⋯ menu and choose Pin to keep it here.' }),
          ),
        )
      : h(
          'div',
          { class: 'card card-group' },
          ...visible.map((s) => {
            const { isMain, isSide } = marksFor(s.root, s.path, s.kind === 'file')
            const path = files.pathLabels(s.root, s.path)
            const root = ROOT_LOOK[s.root]?.name ?? s.root
            const name = s.label || path.at(-1) || root
            return h('div', { class: `fs-entry${isMain ? ' on' : ''}${isSide ? ' in-side' : ''}`, key: `shortcut:${s.root}:${s.path}` }, renameField(files, s, 'shortcut') ?? h(
              'button',
              { class: `setrow fs-shortcut${isMain ? ' on' : ''}`, key: `my:${s.root}:${s.path}`, 'aria-current': isMain ? 'page' : null, onclick: event => event.altKey && go.side?.()?.available() && s.kind === 'file' ? go.side().openSide({ kind: 'file', root: s.root, path: s.path }) : files.openShortcut(s, go) },
              s.kind === 'file' ? h('div', { class: 'icon-tile', style: { background: tileOf(s.path).bg, color: tileOf(s.path).fg } }, icon.file(14), h('span', { text: tileOf(s.path).label })) : h('div', { class: 'icon-tile fs-foldertile' }, icon.folder(18)),
              h('div', { class: 'fs-words' }, h('div', { class: 'fs-name', text: name }), h('div', { class: 'fs-meta', text: [root, ...path.slice(0, -1)].join(' › ') })),
              icon.chevronRight(10),
            ), s.kind === 'file' && go.side?.()?.available() ? h('span', { class: 'row-side-action' }, go.side().affordance({ kind: 'file', root: s.root, path: s.path })) : null,
            isSide ? h('span', { class: 'row-side-mark', title: 'Open in side panel', 'aria-label': 'Open in side panel' }, icon.panelRight(13)) : null,
            renamingHere(files, s, 'shortcut') ? null : h('button', { class: 'iconbtn content-mark fs-shortcutmenu', title: `Actions for ${name}`, 'aria-label': `Actions for ${name}`, onclick: () => files.shortcutMenu(s, home) }, icon.dots(18)))
          }),
        ),
  )
}

// Recent files in Your files (outside Loam files), newest first under day
// headings, with Everyone / You / Agents segmented filter and 3+ folder/day
// grouping expandable in place.
function homeRecent(files, home, go) {
  const rec = files.st.recent
  const marksFor = openFileMarks(files, go)
  const filter = segmentedControl({
    label: 'Filter recent files',
    value: rec.who,
    choose: (who) => files.setRecentWho(who),
    options: [
      { id: 'all', label: 'Everyone' },
      { id: 'you', label: 'You' },
      { id: 'agents', label: 'Agents' },
    ],
    props: { class: 'segmented fs-filter' },
  })

  let content
  if (!rec.loaded && rec.loading) {
    content = h('div', { class: 'fs-recent-empty', text: 'Loading…' })
  } else if (rec.error) {
    content = errorBox(rec.error, rec.status, () => files.loadRecent())
  } else if (rec.days.length === 0) {
    const [lead, detail] = rec.who === 'you'
      ? ['Nothing of yours yet', 'Notes you write, here or on any synced device, show up here.']
      : rec.who === 'agents'
        ? ['Nothing from your agents yet', 'Files your agents make for you show up here.']
        : ['Nothing here yet', 'Files you and your agents make show up here, newest first.']
    content = h(
      'div',
      { class: 'fs-recent-empty', key: `recent:empty:${rec.who}` },
      h('div', { class: 'fs-recent-empty-title', text: lead }),
      h('p', { text: detail }),
    )
  } else {
    const blocks = []
    for (const dayGroup of rec.days) {
      blocks.push(h('div', { class: 'fs-recent-day', key: `day:${dayGroup.day_key}`, text: dayGroup.day }))
      for (const item of dayGroup.items) {
        if (item.kind === 'group') {
          const open = rec.expanded.has(item.id)
          const parentPath = parentOf(item.folder)
          const where = shortFolderPath(parentPath || item.folder)
          const fullWhere = item.folder ? formatFolderPath(item.folder) : null
          const whoName = item.author?.kind === 'owner' ? 'You' : item.author?.name || 'Agent'
          blocks.push(
            h(
              'div',
              { class: `fs-recent-group${open ? ' open' : ''}`, key: `rgroup:${item.id}` },
              h(
                'button',
                { class: 'setrow fs-recent-row fs-recent-grouprow', type: 'button', 'aria-expanded': String(open), onclick: () => files.toggleRecentGroup(item.id) },
                h(
                  'span',
                  { class: 'fs-stack', 'aria-hidden': 'true' },
                  h('span', { class: 'fs-stack-cnt', text: String(item.count) }),
                  h('span', { class: 'fs-stack-av' }, recentAvatar(item.author, home, 18)),
                ),
                h(
                  'div',
                  { class: 'fs-words' },
                  h('div', { class: 'fs-name', text: item.label }),
                  h('div', { class: 'fs-meta', title: fullWhere, text: `${whoName} · ${where}` }),
                ),
                h('span', { class: 'fs-recent-when', text: recentWhen(item.modified, dayGroup.day) }),
                h('span', { class: 'fs-recent-chev' }, icon.chevronRight(10)),
              ),
              open
                ? h(
                    'div',
                    { class: 'fs-recent-kids', key: `rkids:${item.id}` },
                    ...(item.items ?? []).map((child) => {
                      const { isMain, isSide } = marksFor('vault', child.path, true)
                      return h(
                        'button',
                        {
                          class: `setrow fs-recent-kid${isMain ? ' on' : ''}${isSide ? ' in-side' : ''}`,
                          key: `rkid:${child.path}`,
                          type: 'button',
                          onclick: (event) => {
                            if (event?.altKey && go.side?.()?.available()) go.side().openSide({ kind: 'file', root: 'vault', path: child.path, row: child.row })
                            else go('vault', child.path, { isFile: true, row: child.row })
                          },
                        },
                        h('span', { class: 'fs-recent-kid-ic' }, icon.file(14)),
                        h('div', { class: 'fs-words' }, h('div', { class: 'fs-name', text: displayFileName(child.name) })),
                      )
                    }),
                  )
                : null,
            ),
          )
        } else {
          const { isMain, isSide } = marksFor('vault', item.path, true)
          const metaParts = [shortFolderPath(item.folder)]
          if (item.author?.kind === 'agent' && item.author.name) metaParts.push(item.author.name)
          const fullWhere = item.folder ? formatFolderPath(item.folder) : null
          const side = go.side?.()
          const sideItem = { kind: 'file', root: 'vault', path: item.path, row: item.row }
          blocks.push(
            h(
              'div',
              { class: `fs-entry fs-recent-entry${isMain ? ' on' : ''}${isSide ? ' in-side' : ''}`, key: `recent:${item.path}` },
              h(
                'button',
                {
                  class: `setrow fs-recent-row${isMain ? ' on' : ''}`,
                  type: 'button',
                  'aria-current': isMain ? 'page' : null,
                  onclick: (event) => {
                    if (event?.altKey && side?.available()) side.openSide(sideItem)
                    else go('vault', item.path, { isFile: true, row: item.row })
                  },
                },
                recentAvatar(item.author, home, 30),
                h(
                  'div',
                  { class: 'fs-words' },
                  h('div', { class: 'fs-name', text: displayFileName(item.name) }),
                  h('div', { class: 'fs-meta', title: fullWhere, text: metaParts.join(' · ') }),
                ),
                h('span', { class: 'fs-recent-when', text: recentWhen(item.modified, dayGroup.day) }),
              ),
              side?.available() ? h('span', { class: 'row-side-action' }, side.affordance(sideItem)) : null,
              isSide ? h('span', { class: 'row-side-mark', title: 'Open in side panel', 'aria-label': 'Open in side panel' }, icon.panelRight(13)) : null,
            ),
          )
        }
      }
    }
    content = h(
      'div',
      { class: 'fs-recent-list', key: `recent:list:${rec.who}:${rec.window}` },
      ...blocks,
      rec.hasMore
        ? h('button', {
            class: 'fs-section-action fs-recent-more',
            type: 'button',
            disabled: rec.loading,
            onclick: () => files.showMoreRecent(),
            text: rec.loading ? 'Loading…' : 'Show more',
          })
        : null,
    )
  }

  return h(
    'section',
    { class: 'fs-section fs-recent', key: 'fs:recent', 'aria-label': 'Recent' },
    h('div', { class: 'fs-section-head fs-recent-head' }, h('h2', { class: 'kicker fs-kicker', text: 'Recent' }), filter),
    content,
  )
}

// Optional one-tap quick actions from the core quick-actions plugin.
// Plain labels only — no folder codes.
function homeActions(home) {
  if (!home || (!home.showNewNote && !home.showDailyNote)) return null
  const buttons = []
  if (home.showNewNote) {
    buttons.push(h(
      'button',
      { class: 'fs-action fs-newinbox', type: 'button', onclick: home.onInbox },
      h('span', { class: 'fs-actionglyph', 'aria-hidden': 'true' }, icon.plus(16)),
      h('span', { class: 'fs-actionlabel', text: 'New note' }),
    ))
  }
  if (home.showDailyNote) {
    buttons.push(h(
      'button',
      { class: 'fs-action fs-daily', type: 'button', onclick: home.onDaily },
      h('span', { class: 'fs-actionglyph', 'aria-hidden': 'true' }, icon.sun(16)),
      h('span', { class: 'fs-actionlabel', text: 'Today’s note' }),
    ))
  }
  return h('div', { class: `fs-actions-home${buttons.length === 1 ? ' single' : ''}`, key: 'fs:actions' }, ...buttons)
}

// The header, the title and the list of one folder — the phone's whole Files
// screen and the desktop's list column. `go(root, path, opts)` is the app's,
// because going somewhere is also writing an address.
function filesUploadBanner(files, home) {
  const { st } = files
  const out = []
  const bg = st.activeUploadSheet
  if (bg && st.sheet !== bg) {
    const active = bg.items.filter((i) => i.state === 'pending' || i.state === 'uploading' || i.state === 'reconnecting')
    if (active.length > 0) {
      const lead = active[0]
      const pct = lead.total > 0 ? Math.min(100, Math.floor((lead.loaded / lead.total) * 100)) : 0
      const reconnecting = lead.state === 'reconnecting'
      out.push(
        h(
          'button',
          { class: 'fs-uploadbanner', type: 'button', key: 'fs:bg-upload', onclick: () => files.reopenUploadSheet() },
          h('div', { class: 'fs-uploadbanner-top' },
            h('span', { class: 'fs-uploadbanner-name', text: active.length > 1 ? `Uploading ${active.length} files` : `${reconnecting ? 'Reconnecting' : 'Uploading'} ${lead.name}` }),
            h('span', { class: 'fs-uploadbanner-pct', text: `${pct}%` }),
          ),
          h('div', { class: 'fs-progress' },
            h('div', { class: `fs-progressbar${reconnecting ? ' reconnecting' : ''}`, style: { width: `${pct}%` } }),
          ),
          h('div', { class: 'fs-uploadbanner-sub', text: reconnecting ? (lead.statusNote || 'Connection interrupted — reconnecting…') : `${formatBytes(lead.loaded)} of ${formatBytes(lead.total)} · Tap to view` }),
        ),
      )
    }
  }
  for (const rec of st.interruptedUploads ?? []) {
    const pct = rec.size > 0 ? Math.min(100, Math.floor(((rec.offset || 0) / rec.size) * 100)) : 0
    out.push(
      h(
        'div',
        { class: 'fs-uploadbanner paused', key: `fs:paused:${rec.id}`, role: 'status' },
        h('div', { class: 'fs-uploadbanner-top' },
          h('span', { class: 'fs-uploadbanner-name', text: `Paused: ${rec.filename}` }),
          h('span', { class: 'fs-uploadbanner-pct', text: `${pct}%` }),
        ),
        h('div', { class: 'fs-progress' },
          h('div', { class: 'fs-progressbar paused', style: { width: `${pct}%` } }),
        ),
        h('div', { class: 'fs-uploadbanner-sub', text: `${formatBytes(rec.offset || 0)} of ${formatBytes(rec.size)} saved — choose the file to resume` }),
        h('div', { class: 'fs-uploadbanner-acts' },
          home?.resumeUpload
            ? h('button', { class: 'pillbtn primary fs-uploadact', type: 'button', text: 'Resume', onclick: () => home.resumeUpload(rec) })
            : null,
          h('button', { class: 'pillbtn fs-uploadact', type: 'button', text: 'Cancel', onclick: () => files.cancelInterruptedUpload(rec) }),
        ),
      ),
    )
  }
  return out
}

export function folderView(files, { go, wide, collapse = null, historyBack = null, returnBack = null, home = null, showParent = true }) {
  const { st } = files
  const atRoot = !st.root
  const atLoam = st.root === 'loam'
  const own = files.pluginRoot?.() ?? null
  const loamList = st.roots.loamFiles ?? []
  const loamPaths = new Set(loamList.map((item) => item.path))
  const inLoamTop = st.root === 'vault' && loamPaths.has(st.path)
  const rootRow = st.roots.items.find((r) => r.root === st.root) ?? null
  const rootName = atLoam ? 'Loam files' : rootRow?.name ?? ROOT_LOOK[st.root]?.name ?? st.root
  const folderRow = atLoam ? null : st.listing.folder ?? (st.path === '' && rootRow ? { root: st.root, path: '', kind: 'folder', name: rootName, capabilities: rootRow.capabilities } : !atRoot && !own && !st.listing.error ? { root: st.root, path: st.path, kind: 'folder', name: st.path === '' ? rootName : nameOf(st.path) } : null)
  const folderCaps = capsOf(folderRow)
  const canAdd = !atRoot && !atLoam && folderCaps.create
  // A plugin's root opened cold, before its plugin has registered: no
  // heading yet (its address, "@<id>", is not a name).
  const coldPlugin = !own && typeof st.root === 'string' && st.root.startsWith('@')
  const path = atLoam ? [] : files.pathLabels(st.root, st.path, st.listing.folder)
  const title = atRoot ? 'Files' : atLoam ? 'Loam files' : own ? own.name : coldPlugin ? '' : path.at(-1) ?? rootName
  const parent = atRoot ? null : atLoam ? (ROOT_LOOK.vault.name) : inLoamTop ? 'Loam files' : st.path === '' ? 'Files' : path.at(-2) ?? rootName
  const sub = atRoot || coldPlugin ? ''
    : atLoam ? 'What Loam needs to run. You’ll rarely need this: everything here also shows up where it is used, in a chat or a note.'
      : own ? (own.desc || '')
        : st.path === '' ? (rootRow?.desc ?? ROOT_LOOK[st.root]?.desc ?? '')
          : [rootName, ...path].join(' › ')
  const pinned = !atRoot && !atLoam && !own && home?.isShortcut ? home.isShortcut(st.root, st.path) : false
  const listingNotFound = Boolean(!atRoot && !atLoam && !own && st.listing.error && st.listing.status === 404)

  // The home's header is the Chats header, class for class, so the two tabs
  // start at the same place: no back row above it and no line under it.
  const head = atRoot
    ? h('div', { class: wide ? 'list-head fs-homehead' : 'home-head fs-homehead' }, historyBack, h('div', { class: 'display', text: 'Files' }), historyBack ? null : returnBack, collapse)
    : h(
    'div',
    { class: 'fs-head' },
    historyBack ?? returnBack,
    showParent && !historyBack && parent !== null
      ? h(
          'button',
          {
            class: 'backbtn fs-back',
            title: wide ? `Open parent folder: ${parent}` : `Back to ${parent}`,
            onclick: () => {
              if (atLoam) go('vault', '', { isFile: false })
              else if (inLoamTop) go('loam', '', { isFile: false })
              else go(st.path === '' ? null : st.root, parentOf(st.path), { isFile: false })
            },
          },
          icon.chevronLeft(20),
          h('span', { text: parent }),
        )
      : null,
    h('div', { class: 'headspace' }),
    home?.toggleShortcut && !own && !atLoam && !listingNotFound
      ? h('button', { class: 'iconbtn fs-menu', title: 'This folder', 'aria-label': 'This folder', onclick: () => { if (!st.archive?.busy) st.archive = null; st.sheet = { kind: 'folder', resource: folderRow, renameSlot: 'folder', name: title, on: pinned, toggle: () => home.toggleShortcut(st.root, st.path) }; go.redraw?.() } }, icon.dots(18))
      : null,
    canAdd
      ? h('button', { class: 'roundbtn fs-add', title: 'Add to this folder', onclick: () => { st.sheet = { kind: 'add' }; go.redraw() } }, icon.plus(20))
      : !atRoot && !atLoam && !own && !st.listing.loading && !st.listing.error && folderRow
        ? h('span', { class: 'fs-tag', text: 'Read-only' })
        : null,
    collapse,
  )

  const body = [...filesUploadBanner(files, home)]
  if (home?.resumeChooser) body.push(home.resumeChooser)
  if (atRoot) {
    if (!st.roots.loaded) body.push(h('div', { class: 'fs-quiet', text: 'Loading…' }))
    else if (st.roots.error) body.push(errorBox(st.roots.error, st.roots.status, () => files.loadRoots()))
    else if (st.roots.items.length === 0) body.push(h('div', { class: 'fs-quiet', text: 'The host offers no files.' }))
    const qa = homeActions(home)
    if (qa) body.push(qa)
    const places = []
    for (const r of st.roots.items) {
      const glyph = r.root === 'spaces' ? icon.spark(22) : icon.folder(22)
      places.push(
        h(
          'button',
          { class: 'fs-place', key: `root:${r.root}`, type: 'button', onclick: () => go(r.root, '') },
          h('span', { class: 'fs-place-tile', 'aria-hidden': 'true' }, glyph),
          h('div', { class: 'fs-rootwords' }, h('div', { class: 'fs-rootname', text: r.name }), r.homeDesc ? h('div', { class: 'fs-rootdesc', text: r.homeDesc }) : null),
          icon.chevronRight(11),
        ),
      )
    }
    for (const r of files.registry.entries('files.root', {})) {
      places.push(
        h(
          'button',
          { class: 'fs-place', key: `root:@${r.id}`, type: 'button', onclick: () => go(`@${r.id}`, '') },
          h('span', { class: 'fs-place-tile', 'aria-hidden': 'true' }, typeof r.icon === 'function' ? r.icon(22) : icon[r.icon]?.(22) ?? icon.folder(22)),
          h('div', { class: 'fs-rootwords' }, h('div', { class: 'fs-rootname', text: r.name }), r.desc ? h('div', { class: 'fs-rootdesc', text: r.desc }) : null),
          icon.chevronRight(11),
        ),
      )
    }
    if (places.length > 0) body.push(h('div', { class: 'fs-places', key: 'fs:places' }, ...places))
    if (st.roots.loaded && !st.roots.error) {
      body.push(homePinned(files, home, go))
      body.push(homeRecent(files, home, go))
    }
  } else if (atLoam) {
    if (!st.roots.loaded) body.push(h('div', { class: 'fs-quiet', text: 'Loading…' }))
    else if (st.roots.error) body.push(errorBox(st.roots.error, st.roots.status, () => files.loadRoots()))
    else if (loamList.length === 0) body.push(h('div', { class: 'fs-quiet', text: 'No Loam files folders found.' }))
    else {
      body.push(
        h(
          'div',
          { class: 'card card-group fs-loam-list' },
          ...loamList.map((item) =>
            h(
              'button',
              {
                class: 'setrow fs-loam-row',
                key: `loam:${item.path}`,
                type: 'button',
                onclick: () => go('vault', item.path, { isFile: false, row: item.resource }),
              },
              h('div', { class: 'icon-tile fs-foldertile' }, icon.folder(18)),
              h(
                'div',
                { class: 'fs-words' },
                h('div', { class: 'fs-name', text: item.name }),
                h('div', { class: 'fs-meta', text: item.description }),
              ),
              item.resource?.modified ? h('span', { class: 'fs-recent-when', text: when(item.resource.modified) }) : null,
              icon.chevronRight(10),
            ),
          ),
        ),
      )
    }
  } else if (!own && st.root?.startsWith?.('@')) {
    body.push(h('div', { class: 'fs-quiet', 'aria-busy': 'true' }))
  } else if (own) {
    if (st.listing.error) body.push(errorBox(st.listing.error, st.listing.status, () => files.loadFolder()))
    else body.push(files.registry.invoke(own, 'render', { files, go: fromList(go, st.root), wide, home, entry: (row, extras = {}) => fileEntry(files, row, { ...extras, go: fromList(go, st.root), home }) }))
  } else if (listingNotFound) {
    body.push(notFoundBox({ kind: 'folder', wide, go, files }))
  } else if (st.listing.error) {
    body.push(errorBox(st.listing.error, st.listing.status, () => files.loadFolder()))
  } else if (st.listing.loading && st.listing.rows.length === 0) {
    body.push(h('div', { class: 'fs-quiet', text: 'Loading…' }))
  } else {
    const atVaultTop = st.root === 'vault' && st.path === ''
    const visibleRows = atVaultTop ? st.listing.rows.filter((row) => !loamPaths.has(row.path)) : st.listing.rows
    if (visibleRows.length === 0) {
      body.push(emptyState({ object: 'folder', size: 'small', title: 'Nothing here yet', body: firstUseActive() ? 'Keep files here with your agents.' : 'What you or your agents put in this folder shows up here.', props: { class: 'fs-quiet' } }))
    } else {
      const marksFor = openFileMarks(files, go)
      body.push(
        h(
          'div',
          { class: 'card card-group' },
          ...visibleRows.map((row) => fileEntry(files, row, { go, home, marksFor })),
        ),
      )
    }
    if (st.listing.cursor) {
      body.push(
        h('button', {
          class: 'pillbtn content-mark fs-more',
          disabled: st.listing.loading,
          onclick: () => files.loadFolder(true),
          text: st.listing.loading ? 'Loading…' : st.listing.total !== null ? `Show more (${st.listing.rows.length} of ${st.listing.total})` : 'Show more',
        }),
      )
    }
    if (atVaultTop && loamList.length > 0) {
      body.push(
        h(
          'div',
          { class: 'fs-loam-foot', key: 'fs:loamfoot' },
          h(
            'button',
            { class: 'fs-loam-entry', key: 'fs:loamfiles', type: 'button', onclick: () => go('loam', '', { isFile: false }) },
            h('span', { class: 'fs-loam-tile', 'aria-hidden': 'true' }, icon.cog(18)),
            h(
              'div',
              { class: 'fs-words' },
              h('div', { class: 'fs-name', text: 'Loam files' }),
              h('div', { class: 'fs-meta', text: 'What Loam needs to run. You’ll rarely need this.' }),
            ),
            icon.chevronRight(10),
          ),
        ),
      )
    }
  }

  return h(
    'div',
    { class: `fs-folder${wide ? ' wide' : ''}${atRoot ? ' athome' : ''}`, key: 'fs:folder' },
    head,
    atRoot || listingNotFound ? null : h('div', { class: 'fs-titles' }, renameField(files, folderRow, 'folder') ?? h('div', { class: 'display fs-title', text: title }), sub ? h('div', { class: 'fs-sub', text: sub }) : null),
    wide && st.file ? null : noticeLine(files),
    h('div', { class: 'scroll fs-scroll' }, ...body.filter(Boolean)),
  )
}

function notFoundBox({ kind = 'folder', wide = false, go = null, files = null }) {
  const back = () => (go ? go('vault', '', { isFile: false }) : files?.show?.('vault', ''))
  const backBtn = h('button', { type: 'button', class: 'pillbtn secondary fs-notfound-back', text: 'Back to Your files', onclick: back })
  const askBtn = askAgentButton({
    message: `Not found. This ${kind === 'file' ? 'file' : 'folder'} isn’t there. It may have moved, or the address may be wrong.`,
    status: 404,
    surface: 'files-not-found',
    page: 'Files',
    inThread: false,
    variant: 'pill',
  })
  return emptyState({
    object: kind === 'file' ? 'page' : 'folder',
    size: wide ? 'small' : 'pane',
    title: 'Not found',
    body: 'This file or folder isn’t there. It may have moved, or the address may be wrong.',
    action: askBtn ? h('div', { class: 'error-actions error-actions-center' }, backBtn, askBtn) : backBtn,
    props: { class: 'fs-notfound', role: 'status' },
  })
}

// Host failures retain their sentence. Text size/type refusals are explained
// by the viewer with its own actions, rather than exposing transport wording.
function errorBox(message, status, retry, extra = null) {
  const lead = status === 401 ? 'The host would not let this page in.' : status === 403 ? 'The host does not allow this here.' : status === 404 ? 'Not found.' : status === 503 ? 'Files is not available from the host right now.' : null
  const text = message || 'Something went wrong.'
  const actions = retry ? [h('button', { class: 'pillbtn', text: 'Try again', onclick: retry })] : []
  const ask = askAgentButton({
    message: lead ? `${lead} ${text}` : text,
    status: typeof status === 'number' ? status : null,
    surface: 'files-error',
    page: 'Files',
    inThread: false,
    variant: 'banner',
  })
  return h(
    'div',
    { class: 'banner banner-retry', role: 'alert', 'data-error-handoff': 'own' },
    lead ? h('div', { class: 'fs-errlead', text: lead }) : null,
    h('div', { text }),
    extra,
    actions.length || ask ? h('div', { class: 'banner-actions' }, ...actions, ask) : null,
  )
}

function downloadButton(f, label = 'Download', className = 'pillbtn content-mark fs-dlbtn') {
  return h('a', { class: className, href: downloadHref(f.root, f.path), download: nameOf(f.path), text: label })
}

// One file: its header, its name and what it is, and the file — previewed,
// edited or offered as a download.
// Where an editor's save stands, in one quiet word for the header.
export function saveState(f, changed) {
  if (f.conflict) return { word: 'Not saved · changed on the host', tone: 'bad' }
  if (f.saving) return { word: 'Saving…', tone: 'quiet' }
  if (f.failed) return { word: 'Couldn’t save', tone: 'bad' }
  if (changed) return { word: 'Edited', tone: 'quiet' }
  if (f.flash.startsWith('Saved')) return { word: f.flash, tone: 'good' }
  return null
}

export function filePanelActions(files, options = {}) {
  const f = files?.st?.file
  if (!f || f.loading || f.error) return []
  return resolveFilePanels(files, f, options).actions
}

// Shared link target rule for every link in the app (chats, Files previews,
// the side panel, and editor plugins): plain click opens beside when the
// layout has room (or full-screen on phones), Cmd/Ctrl-click opens in main,
// and links out of app-wide overlays open in main.
export function linkTarget(event, { wide = false, panel = 'main', overlay = false, forcePanel = null } = {}) {
  if (forcePanel) return forcePanel
  if (overlay) return 'main'
  if (event?.metaKey || event?.ctrlKey) return 'main'
  if (wide) return 'side'
  return panel === 'side' ? 'side' : 'main'
}

export function hasCustomFileViewer(files, f, options = {}) {
  if (!f) return false
  const context = { files, file: f, options, slot: 'viewer' }
  return files.registry.entries('files.viewer', context).some(entry => !entry.component && entry.slot === 'viewer')
}

// Collect hosted companion panels (`files.viewer`, slot `panel`) and primary
// header actions (`files.action`, slot `action`, plus panel toggle actions and
// read-aloud) once for a file, so main and side render the same primary
// controls (e.g. Share, Comments toggle with count) for every viewer.
export function fileHeaderParts(files, f, { wide = true, side = false, close = null, go = null, home = null, readAloud = null } = {}) {
  if (!f) return { hosted: [], panelActions: [], actions: [] }
  const { actions: panelActions, hosted } = f.loading || f.error
    ? { actions: [], hosted: [] }
    : resolveFilePanels(files, f, { wide, side, close, go, home })
  const pluginActions = files.registry.draw('files.action', { slot: 'action', file: f, files })
  const actions = [readAloud?.glyph ?? null, ...pluginActions, ...panelActions].filter(Boolean)
  return { hosted, panelActions, actions }
}

export function openFileMenu(files, f, home, { openFolder = null, side = false, includeDelete = true } = {}) {
  if (!f) return
  const ownRoot = f.plugin ? files.pluginRoot?.(f.root) : null
  if (ownRoot?.menu) return files.itemsMenu(f.row, ownRoot.menu(f.path, { side }))
  return files.resourceMenu({ ...f.row, root: f.root, path: f.path, kind: 'file' }, home, { openFolder, side, viewer: true, includeDelete })
}

export function fileView(files, options) {
  const context = { files, file: files.st.file, options, defaultView: () => builtinFileView(files, options) }
  return files.registry.component('core.files.viewer', context)
}

function builtinFileView(files, { close, closeLabel, historyBack = null, wide, side = false, sideChrome = null, sideFallbackHeader = null, headerParts = null, field, onLink = null, onTool = null, go = null, returnBack = null, embed = null, mic = null, take = null, notice = null, readAloud = null, audioBar = null, home = null, backToThread = null, openFolder = returnBack ? close : null }) {
  const back = backToThread ? { label: 'Back to thread', title: historyBack?.title ?? 'Back to thread',
    go: historyBack?.go ?? backToThread, shortcut: Boolean(historyBack) } : historyBack
  const context = { files, file: files.st.file, options: { close, closeLabel, wide, side, sideChrome, field, onLink, onTool, go, returnBack, embed, mic, take, notice, readAloud, audioBar, home }, slot: 'viewer' }
  const viewers = files.registry.entries('files.viewer', context).filter(entry => !entry.component && entry.slot === 'viewer')
  for (let i = viewers.length - 1; i >= 0; i--) {
    if (files.st.file) files.st.file.openFolder = openFolder ?? close
    const up = close && { title: `Back to ${closeLabel}`, go: close, label: `Back to ${closeLabel}` }
    const leading = side && sideChrome ? null : historyBackButton(back ?? up)
    if (files.st.renaming) files.st.renaming.claimed = false
    const viewerRename = (opts = {}) => files.renameField(files.st.file?.row, { slot: 'title', ...opts })
    const content = files.registry.invoke(viewers[i], 'render', {
      ...context,
      renameField: viewerRename,
      options: { ...context.options, close: null, returnBack: null, openFolder: openFolder ?? close },
    })
    if (content) {
      const fallbackRename = files.st.file && !files.st.renaming?.claimed
        ? renameField(files, files.st.file.row, 'title')
        : null
      return h('div', { class: 'fs-custom-view', key: `viewer:${files.st.file.id ?? `${files.st.file.root}:${files.st.file.path}`}` },
        leading,
        fallbackRename ? h('div', { class: 'fs-custom-rename', key: 'viewer-rename' }, fallbackRename) : null,
        h('div', { class: 'fs-custom-content', key: 'viewer-content' }, content))
    }
  }
  const f = files.st.file
  if (!f) return null
  // A plugin that draws Markdown files (a `files.viewer` in its manifest) may
  // still be starting on the page's first load: hold a quiet, empty place
  // until it has, rather than flash this preview first (2026-11-16).
  if (f.view === 'markdown' && !f.error && files.pluginPending?.('files.viewer')) return h('div', { key: 'files-viewer-waiting', class: 'fs-viewer-waiting', 'aria-busy': 'true' })
  const name = nameOf(f.path)
  const htmlPreview = f.view === 'html' && f.mode === 'preview' && !f.metadataLoading && !f.metadataError && !renamingHere(files, f.row, 'title')
  const editable = f.caps.write && !f.error && !f.loading && (f.view === 'markdown' || f.view === 'text' || (f.view === 'html' && f.textLoaded))
  const changed = files.dirty()
  const tabs =
    (f.view === 'markdown' && !f.error) || f.view === 'html'
      ? segmentedControl({ label: 'File view', value: f.mode, choose: mode => files.setMode(mode),
          options: [{ id: 'preview', label: 'Preview' }, { id: 'edit', label: f.view === 'html' || !editable ? 'Source' : 'Edit' }] })
      : null
  const viewable = ['image', 'pdf', 'audio', 'video'].includes(f.view) || (f.view === 'html' && f.mode === 'preview')
  const reason = viewable ? '' : readOnlyReason(f.row)
  const saved = editable ? saveState(f, changed) : null
  const saveWord = editable && saved ? h('span', { class: `fs-saved ${saved.tone}`, role: 'status', text: saved.word }) : null
  const readOnly = !editable && !f.loading && !viewable && !(f.view === 'other' && f.row?.authority === 'user')
    ? h('span', { class: 'fs-tag', title: reason || null, text: 'Read-only' }) : null
  const modeLabel = f.mode === 'preview' ? (editable ? 'Edit' : 'Source') : 'Preview'
  const modeToggle = tabs ? h('button', { class: 'iconbtn fs-mode-toggle', title: modeLabel, 'aria-label': modeLabel, onclick: () => files.setMode(f.mode === 'preview' ? 'edit' : 'preview') }, f.mode === 'preview' ? icon.pencil(18) : icon.file(18)) : null
  // Secondary actions (Reload, Open in new tab, Copy link, Download, View source)
  // live inside ⋯ in main view just as they do in the side panel and on phones.
  const openMenu = () => openFileMenu(files, f, home, { openFolder, side })
  // The toolbar: in the header on a desktop, and on a phone in a bar of its
  // own under the field, which the viewport keeps above the keyboard.
  const tools =
    editable && f.view === 'markdown' && f.mode === 'edit' && onTool
      ? h(
          'div',
          { class: `fs-tools${wide ? ' inhead' : ''}`, role: 'toolbar', 'aria-label': 'Formatting', key: 'fs-tools' },
          ...TOOLS.map((t) => h('button', { class: `iconbtn fs-tool fs-tool-${t.kind}`, type: 'button', title: t.title, 'aria-label': t.title, text: t.glyph ? null : t.label, disabled: Boolean(take), onmousedown: (e) => e?.preventDefault?.(), onclick: () => onTool(t.kind) }, t.glyph ? icon[t.glyph](16) : null)),
          mic ? h('span', { class: 'fs-toolsep' }) : null,
          mic,
        )
      : null

  const { hosted: hostedPanels, actions } = headerParts ?? fileHeaderParts(files, f, { wide, side, close, go, home, readAloud })
  const menuButton = h('button', { class: 'iconbtn fs-filemenu', title: 'This file', 'aria-label': 'This file', onclick: openMenu }, icon.dots(18))

  const head = side ? (viewers.length && sideFallbackHeader ? sideFallbackHeader() : null) : files.registry.reduce('files.action', { slot: 'toolbar', file: f, files, defaultView: () => htmlPreview
    ? h(
        'div',
        { class: 'fs-htmlbar fs-livehead' },
        historyBackButton(back) ?? returnBack ?? (close ? h('button', { class: 'iconbtn fs-back', title: `Back to ${closeLabel}`, 'aria-label': `Back to ${closeLabel}`, onclick: close }, icon.chevronLeft(18)) : null),
        h('span', { class: 'fs-htmlmark', text: 'HTML' }),
        renameTitle(files, f.row, name, 'fs-htmlname'),
        ...actions,
        menuButton,
      )
    : h(
        'div',
        { class: `fs-head fs-edhead${wide && tools ? ' withtools' : ''}${close && !returnBack ? ' folder-back' : ''}` },
        historyBackButton(back) ?? returnBack ?? (close ? h('button', { class: 'backbtn fs-back', title: closeLabel, onclick: close }, icon.chevronLeft(20), h('span', { text: closeLabel })) : null),
        h('div', { class: 'headspace' }),
        wide ? saveWord : null,
        tabs,
        modeToggle,
        ...actions,
        wide ? readOnly : null,
        menuButton,
      )
  }, null)
  const toolrow = wide && tools ? h('div', { class: 'fs-toolrow' }, tools) : null

  // A supplied editable source opens through the same Files navigation.
  const source =
    f.row?.source && typeof f.row.source.root === 'string' && typeof f.row.source.path === 'string' && go
      ? h(
          'button',
          { class: 'fs-source', onclick: () => go(f.row.source.root, f.row.source.path, { isFile: true }) },
          icon.file(14),
          h('span', { text: `Edit the source: ${ROOT_LOOK[f.row.source.root]?.name ?? f.row.source.root} / ${f.row.source.path}` }),
        )
      : null

  let body
  if (f.loading && !htmlPreview) body = h('div', { class: 'fs-quiet', text: 'Opening…' })
  else if (f.error && !htmlPreview) {
    if (f.status === 404) {
      body = notFoundBox({ kind: 'file', wide, go, files })
    } else {
      const limited = f.status === 415 || f.status === 413
      const size = f.errorBody?.size, max = f.errorBody?.max
      const detail = f.status === 415 ? 'This file can’t be shown as text.'
        : Number.isFinite(size) && Number.isFinite(max) ? `This file is ${bytes(size)}. The text view supports up to ${bytes(max)}.`
        : 'This file is larger than the text view supports.'
      const extra =
        limited
          ? h('div', { class: 'fs-error-detail' }, h('p', { text: detail }),
              f.view === 'html' ? h('button', { class: 'fs-error-action', text: 'Back to preview', onclick: () => files.setMode('preview') }) : null,
              f.caps.download ? downloadButton(f, 'Download', 'fs-error-action fs-dlbtn') : null)
          : null
      body = errorBox(limited ? f.view === 'html' ? 'Source unavailable' : 'Text view unavailable' : f.error, f.status, limited ? null : () => files.openFile(f.root, f.path, f.row, { mode: f.mode }), extra)
    }
  } else if (f.view === 'image' && f.blobUrl) body = h('div', { class: 'fs-media' }, h('img', { class: 'fs-img', src: f.blobUrl, alt: name }))
  else if (f.view === 'pdf' && f.pdfUrl)
    body = h(
      'div',
      { class: 'fs-pdf' },
      // Served from `/api/files/pdf` after server-side `%PDF-` magic check,
      // with `Content-Type: application/pdf`, `nosniff`, `Referrer-Policy:
      // no-referrer`, and `default-src 'none'; object-src 'self';
      // frame-ancestors 'self'`. No `<iframe sandbox>`, which Chromium blocks
      // PDFium inside; "Open full PDF" gives iOS Safari a direct full-document
      // tab where framed PDFs only show page 1.
      h('iframe', { class: 'fs-pdfframe', key: `pdf:${f.root}:${f.path}`, referrerpolicy: 'no-referrer', title: `Preview of ${name}`, src: f.pdfUrl }),
      h('div', { class: 'fs-pdfbar' },
        h('a', { class: 'pillbtn content-mark fs-pdfopen', href: f.pdfUrl, target: '_blank', rel: 'noopener noreferrer' }, icon.external(14), h('span', { text: 'Open full PDF' })),
        f.caps.download ? downloadButton(f, 'Download') : null),
    )
  else if (f.view === 'audio' && f.caps.download)
    body = h(
      'div',
      { class: 'fs-media fs-media-av' },
      h('span', { class: 'fs-chip', text: `${tileOf(name).label} audio` }),
      h('audio', { class: 'fs-audio', controls: true, preload: 'metadata', src: downloadHref(f.root, f.path) }),
      downloadButton(f),
    )
  else if (f.view === 'video' && f.caps.download)
    body = h(
      'div',
      { class: 'fs-media fs-media-av' },
      h('video', { class: 'fs-video', controls: true, playsinline: true, preload: 'metadata', src: downloadHref(f.root, f.path) }),
      downloadButton(f),
    )
  else if (f.view === 'image' || f.view === 'pdf' || f.view === 'audio' || f.view === 'video' || f.view === 'other')
    body = h(
      'div',
      { class: 'fs-media' },
      h('span', { class: 'fs-chip', text: `${tileOf(name).label} file` }),
      f.blobError ? h('div', { class: 'fs-quiet', text: f.blobError }) : null,
      f.caps.download ? downloadButton(f) : h('div', { class: 'fs-quiet', text: 'The host does not offer this file for download.' }),
      f.blobError ? askAgentButton({ message: f.blobError, surface: 'files-media', page: 'Files', action: `Opening "${name}"`, inThread: false, variant: 'pill' }) : null,
    )
  else if (f.mode === 'preview' && f.view === 'markdown')
    body = h(
      'div',
      { class: 'fs-preview md', key: `md:${f.path}` },
      ...markdown(f.draft ?? f.text, { from: { root: f.root, path: f.path }, onLink, anchors: true, vault: true, onTask: f.caps.write && !f.conflict ? (n, checked) => files.tick(n, checked) : null, embed }),
    )
  else if (f.mode === 'preview' && f.view === 'html')
    body = f.liveLoading ? h('div', { class: 'fs-quiet', text: 'Opening preview…' }) : h(
      'div',
      { class: 'fs-htmlframe' },
      h('iframe', { class: 'fs-iframe', key: `html:${f.liveUrl ?? 'static'}:${f.liveReload ?? 0}:${f.revision}`, sandbox: f.liveUrl ? 'allow-scripts allow-same-origin allow-forms allow-popups allow-modals allow-downloads' : '', referrerpolicy: 'no-referrer', title: `Preview of ${name}`, src: f.liveUrl ?? `${previewHref(f.root, f.path)}&rev=${encodeURIComponent(f.revision ?? '')}` }),
      f.liveError ? h('div', { class: 'fs-note', role: 'status' }, `${f.liveError} Showing a static preview.`, ' ', askAgentButton({ message: `${f.liveError} Showing a static preview.`, surface: 'files-live-preview', page: 'Files', action: `Opening live preview of "${name}"`, inThread: false, isPlugin: true, variant: 'inline', compact: true })) : null,
      changed ? h('div', { class: 'fs-note', text: 'This is the saved version. Save to see your changes here.' }) : null,
    )
  else body = h('div', { class: `fs-editwrap${take ? ' taking' : ''}` }, field(f, { readOnly: !editable, mono: f.view !== 'markdown' }), take, wide ? null : tools)

  const contentParts = [
    htmlPreview ? null : h(
      'div',
      { class: 'fs-titles' },
      renameTitle(files, f.row, f.view === 'markdown' ? name.replace(/\.(?:md|markdown)$/i, '') : name, 'display fs-edtitle'),
      openFolder ? h('button', { class: 'fs-location', title: 'Open folder', 'aria-label': `Open folder: ${closeLabel}`, onclick: openFolder }, icon.folder(14), h('span', { text: [ROOT_LOOK[f.root]?.name ?? f.root, ...files.pathLabels(f.root, parentOf(f.path), f.row)].join(' / ') })) : null,
      h('div', { class: 'fs-sub', text: metaOf(f.row) }),
      (!wide || side) && (saveWord || readOnly) ? h('div', { class: 'fs-filestate' }, saveWord, readOnly) : null,
      !editable && !f.loading && reason ? h('div', { class: 'fs-reason', text: reason }) : null,
      source,
    ),
    // On a desktop the bar sits between the title and the text it acts on.
    toolrow,
    readAloud?.player,
    noticeLine(files),
    notice,
    f.schedule && !changed && !f.saving ? h('div', { class: `fs-schedule-save${['broken', 'refused'].includes(f.schedule.state) ? ' bad' : ''}`, role: 'status' },
      h('p', { text: f.schedule.state === 'live' ? `Saved · runs ${f.schedule.words}` : `Saved · ${f.schedule.state_words}` }),
      f.schedule.problem?.line ? h('code', { text: `Line ${f.schedule.problem.line} · ${f.schedule.problem.text}` }) : null,
      ['broken', 'refused'].includes(f.schedule.state) ? askAgentButton({
        message: `Saved · ${f.schedule.state_words}`,
        detail: f.schedule.problem?.line ? `Line ${f.schedule.problem.line} · ${f.schedule.problem.text}` : undefined,
        surface: 'files-schedule',
        page: 'Files',
        action: `Saving schedule "${name}"`,
        inThread: false,
        variant: 'inline',
      }) : null) : null,
    f.conflict ? conflictBox(files, f) : null,
    f.failed && f.flash ? errorBanner({ message: f.flash, className: 'banner banner-retry', surface: 'files-save', page: 'Files', action: `Saving "${name}"`, inThread: false }) : null,
    body,
  ]

  const hasOpenPanel = hostedPanels.some(p => p.open)
  return h(
    'div',
    { class: `fs-file${wide ? ' wide' : ''}${htmlPreview ? ' html-live' : ''}${hostedPanels.length ? ' has-panel' : ''}${hasOpenPanel ? ' panel-open' : ''}`, key: `fs:file:${f.root}:${f.path}` },
    head,
    audioBar,
    ...renderHostedPanels(hostedPanels, { wide, contentParts }),
  )
}

// A fade only at edges with more table to reveal. Observe both the viewport
// and its table so fonts, images and pane resizes update the hint as well.
let tableObserver = null
function tableEdges(wrap) {
  if (!wrap || wrap.isConnected === false) return
  const left = wrap.scrollLeft > 1
  const right = wrap.scrollWidth - wrap.clientWidth - wrap.scrollLeft > 1
  const edges = left && right ? 'both' : left ? 'left' : right ? 'right' : 'none'
  if (wrap.getAttribute('data-edges') !== edges) wrap.setAttribute('data-edges', edges)
  if (left || right) {
    if (wrap.getAttribute('tabindex') !== '0') wrap.setAttribute('tabindex', '0')
    if (wrap.getAttribute('role') !== 'region') wrap.setAttribute('role', 'region')
    if (wrap.getAttribute('aria-label') !== 'Table, scroll horizontally') wrap.setAttribute('aria-label', 'Table, scroll horizontally')
  } else {
    if (wrap.hasAttribute('tabindex')) wrap.removeAttribute('tabindex')
    if (wrap.hasAttribute('role')) wrap.removeAttribute('role')
    if (wrap.hasAttribute('aria-label')) wrap.removeAttribute('aria-label')
  }
}

export function fitPreviewTables(root) {
  if (!tableObserver && globalThis.ResizeObserver) tableObserver = new ResizeObserver((entries) => {
    for (const { target } of entries) tableEdges(target.tagName === 'TABLE' ? target.parentElement : target)
  })
  tableObserver?.disconnect()
  for (const wrap of root.querySelectorAll?.('.tablewrap') ?? []) {
    tableEdges(wrap)
    if (!wrap.__tableEdgesBound) {
      wrap.__tableEdgesBound = true
      wrap.addEventListener?.('scroll', () => tableEdges(wrap), { passive: true })
    }
    tableObserver?.observe(wrap)
    if (wrap.firstElementChild) tableObserver?.observe(wrap.firstElementChild)
  }
}

// What a link that went nowhere said, where the person is.
function noticeLine(files) {
  if (!files.st.notice || files.st.sheet?.kind === 'resource') return null
  const text = files.st.notice
  if (text === FILES_LOCATION_HIDDEN) return h('div', { class: 'listnotice inline', role: 'status', text })
  const ask = askAgentButton({ message: text, surface: 'files-notice', page: 'Files', inThread: false, variant: 'inline', onSent: () => { files.st.notice = '' } })
  return h('div', { class: 'listnotice inline', role: 'status' }, h('span', { class: 'listnotice-text', text }), ask)
}

// A save the host refused because the file moved under it — the vault's sync,
// or an agent writing the same note. Nothing is saved over it until the person
// says which version is kept: theirs (the edit goes, the newer file is read)
// or mine (written over the newer version, and only that version: if it moves
// again, this is asked again).
function conflictBox(files, f) {
  const c = f.conflict
  return h(
    'div',
    { class: 'banner banner-retry fs-conflict', role: 'alert', 'data-error-handoff': 'own' },
    h('div', { class: 'fs-errlead', text: 'This note changed on the host since you opened it.' }),
    h('div', { text: 'Your edit is kept here and has not been saved. Keep yours to write it over the newer version, or take theirs to drop your edit and read what is there now.' }),
    c.message ? h('div', { class: 'fs-hostline', text: c.message }) : null,
    h(
      'div',
      { class: 'fs-actions' },
      c.current ? h('button', { class: 'primary fs-keepmine', disabled: f.saving, text: f.saving ? 'Saving…' : 'Keep mine', onclick: () => files.save({ over: c.current }) }) : null,
      h('button', { class: 'pillbtn fs-taketheirs', disabled: f.saving, text: 'Take theirs', onclick: () => files.reload() }),
      askAgentButton({
        message: 'This note changed on the host since you opened it.',
        detail: c.message || undefined,
        status: 409,
        surface: 'files-conflict',
        page: 'Files',
        action: `Saving "${nameOf(f.path)}"`,
        inThread: false,
        variant: 'banner',
      }),
    ),
  )
}

// The "+" sheet, the name sheet, a choice between files, and the question an
// unsaved edit asks before it is left.
// One file on the upload sheet: going, with how far; stored, under the name
// the host gave it and opened by a tap; or refused, in the host's words, with a
// way to try again where trying again could help.
function uploadRow(files, item, close) {
  const stored = item.state === 'done' ? item.row : null
  const name = stored?.name ?? item.name
  const tile = tileOf(name)
  const pct = item.total > 0 ? Math.min(100, Math.round((item.loaded / item.total) * 100)) : 0
  const reconnecting = item.state === 'reconnecting'
  const active = item.state === 'uploading' || reconnecting
  let meta
  if (item.state === 'done') {
    if (item.resumable) {
      const whereNote = item.relocated ? ' · Saved in Large files' : ' · Ready'
      const renameNote = stored.renamed || stored.name !== item.name ? ` · saved as ${stored.name}` : ''
      meta = `${formatBytes(stored.size ?? item.size)}${whereNote}${renameNote}`
    } else {
      meta = `${bytes(stored.size ?? item.size)} · ${stored.renamed || stored.name !== item.name ? `saved as ${stored.name}` : 'Uploaded'}`
    }
  } else if (item.state === 'cancelled') {
    meta = 'Cancelled'
  } else if (item.state === 'failed') {
    meta = item.error
  } else if (reconnecting) {
    meta = `${item.statusNote || 'Reconnecting…'} · ${formatBytes(item.loaded)} of ${formatBytes(item.total)} saved`
  } else if (item.state === 'uploading') {
    if (item.resumable) {
      if (item.total > 0 && item.loaded >= item.total) meta = `Saving… · ${formatBytes(item.total)}`
      else {
        const parts = [`${formatBytes(item.loaded)} of ${formatBytes(item.total)}`, `${pct}%`]
        const rate = formatRate(item.rate)
        const eta = formatEta(item.eta)
        if (rate) parts.push(rate)
        if (eta) parts.push(eta)
        meta = parts.join(' · ')
      }
    } else {
      meta = `${bytes(item.size)} · ${pct}%`
    }
  } else {
    meta = `${bytes(item.size)} · Waiting`
  }
  const words = h('div', { class: 'fs-words' }, h('div', { class: 'fs-name', text: name }), h('div', { class: `fs-meta${item.state === 'failed' ? ' fs-uploaderror' : ''}`, role: item.state === 'failed' || (stored && item.resumable) ? 'status' : null, text: meta }))
  const tileNode = stored && item.resumable
    ? h('div', { class: 'icon-tile fs-donetile', 'aria-hidden': 'true' }, icon.check(18))
    : h('div', { class: 'icon-tile', style: { background: tile.bg, color: tile.fg } }, h('span', { text: tile.label }))
  const bar = active
    ? h('div', { class: 'fs-progress', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(pct) },
        h('div', { class: `fs-progressbar${reconnecting ? ' reconnecting' : ''}`, style: { width: `${pct}%` } }))
    : null
  const key = `up:${item.id}`
  if (stored) {
    return h('button', { class: `sheetrow fs-uploaded${item.resumable ? ' resumable' : ''}`, key, onclick: () => files.openUploaded(item) }, tileNode, words, icon.chevronRight(10))
  }
  const actions = []
  if (reconnecting && item.handle) {
    actions.push(h('button', { class: 'pillbtn fs-retry', type: 'button', text: 'Resume', onclick: () => item.handle?.resumeNow?.() }))
  }
  if (active && item.resumable) {
    actions.push(h('button', { class: 'pillbtn fs-retry', type: 'button', text: 'Cancel', onclick: () => { files.cancelUploadItem(item); close.redraw?.() } }))
  }
  if (item.state === 'failed' && item.retry) {
    actions.push(h('button', { class: 'pillbtn content-mark fs-retry', type: 'button', text: 'Retry', onclick: () => { files.retryUpload(item); close.redraw?.() } }))
  }
  if (item.state === 'failed' && item.error) {
    const ask = askAgentButton({ message: item.error, surface: 'files-upload', page: 'Files', action: `Uploading "${name}"`, inThread: false, variant: 'inline', compact: true })
    if (ask) actions.push(ask)
  }
  return h(
    'div',
    { class: `sheetrow fs-uploading${item.state === 'failed' ? ' failed' : ''}${item.resumable ? ' resumable' : ''}`, key },
    tileNode,
    h('div', { class: 'fs-uploadwords' }, words, bar, actions.length > 1 ? h('div', { class: 'fs-uploadacts' }, ...actions) : null),
    actions.length === 1 ? actions[0] : null,
  )
}

// A plugin's items in a file's or folder's ⋯ menu, first in it
// (`files.action`, `slot: 'menu'`, 2026-11-17): `render({files, resource})`
// answers `{label, icon, run}` (icon: a function of size, or a core icon's
// name) and core draws the row; choosing it closes the menu, then runs.
function menuItems(files, resource, close) {
  return files.registry.draw('files.action', { slot: 'menu', files, resource }).map((item, i) => {
    if (item?.nodeType) return item
    if (!item?.label || typeof item.run !== 'function') return null
    const glyph = typeof item.icon === 'function' ? item.icon(18) : icon[item.icon]?.(18) ?? null
    return h('button', { class: `sheetrow fs-menu-plugin${item.className ? ` ${item.className}` : ''}`, key: `plugin:${item.id ?? i}`, onclick: () => { files.st.sheet = null; close?.redraw?.(); item.run(resource) } }, glyph, h('span', { text: item.label }))
  }).filter(Boolean)
}

export function addSheet(files, { close, nameField, nameValue = () => nameField.value, chooseUpload = null, uploadChooser = null }) {
  const s = files.st.sheet
  // A save on the way out is quiet: the header already says "Saving…".
  if (!s || s.kind === 'saving') return null
  if (s.kind === 'move') {
    const rootName = ROOT_LOOK[s.resource.root]?.name ?? s.resource.root
    const loc = s.folder ? `${rootName} / ${s.folder.split('/').join(' / ')}` : rootName
    const same = s.folder === parentOf(s.resource.path)
    return [
      h('h2', { class: 'display sheettitle', text: `Move ${s.name}` }),
      h('div', { class: 'fs-move-bar' },
        s.folder ? h('button', { class: 'backbtn fs-move-up', type: 'button', disabled: s.busy, onclick: () => files.browseMove(parentOf(s.folder)) }, icon.chevronLeft(16), h('span', { text: 'Up' })) : null,
        h('div', { class: 'fs-move-loc', text: loc })),
      s.loading ? h('div', { class: 'fs-quiet', text: 'Loading folders…' })
        : s.folders.length ? h('div', { class: 'fs-move-list' }, ...s.folders.map(f =>
            h('button', { class: 'sheetrow fs-move-folder', key: `mv:${f.path}`, type: 'button', disabled: s.busy, onclick: () => files.browseMove(f.path) },
              h('div', { class: 'icon-tile fs-foldertile' }, icon.folder(16)),
              h('span', { text: f.name }), icon.chevronRight(10))))
          : h('div', { class: 'fs-quiet', text: 'No subfolders here.' }),
      s.error ? h('p', { class: 'fs-delete-error', role: 'alert', 'data-error-handoff': 'own', text: s.error }) : null,
      s.error ? askAgentButton({ message: s.error, surface: 'files-move', page: 'Files', inThread: false, variant: 'quiet', onSent: close }) : null,
      h('div', { class: 'fs-actions fs-move-actions', 'aria-busy': String(s.busy) },
        h('button', { class: 'pillbtn', type: 'button', disabled: s.busy, text: 'Cancel', onclick: close }),
        h('button', { class: 'pillbtn primary fs-move-submit', type: 'button', disabled: s.busy || same, text: s.busy ? 'Moving…' : 'Move here', onclick: files.confirmMove })),
    ]
  }
  if (s.kind === 'delete') {
    return [
      h('h2', { class: 'display sheettitle', text: 'Delete file?' }),
      h('p', { class: 'fs-delete-copy' }, h('strong', { text: s.name }), ' will be moved to trash.'),
      s.dirty ? h('p', { class: 'fs-delete-copy', text: 'Unsaved changes will be discarded.' }) : null,
      s.error ? h('p', { class: 'fs-delete-error', role: 'alert', 'data-error-handoff': 'own', text: s.error }) : null,
      s.error ? askAgentButton({ message: s.error, surface: 'files-delete', page: 'Files', inThread: false, variant: 'quiet', onSent: close }) : null,
      h('div', { class: 'fs-actions fs-delete-actions', 'aria-busy': String(s.busy) },
        h('button', { class: 'pillbtn', type: 'button', disabled: s.busy, text: 'Cancel', onclick: close }),
        h('button', { class: 'pillbtn primary fs-delete-submit', type: 'button', disabled: s.busy, text: s.busy ? 'Deleting…' : 'Delete file', onclick: files.confirmDelete }),
      ),
    ]
  }
  if (s.kind === 'leave') {
    return [
      h('div', { class: 'display sheettitle', text: 'Leave without saving?' }),
      h('div', { class: 'fs-sub fs-leavetext', text: `${s.name} has changes that are not saved.` }),
      h(
        'div',
        { class: 'fs-actions' },
        h('button', { class: 'primary fs-keepediting', text: 'Keep editing', onclick: close }),
        h('button', { class: 'pillbtn dangertext fs-leave', text: 'Leave without saving', onclick: () => s.proceed() }),
      ),
    ]
  }
  if (s.kind === 'items') {
    return [
      h('div', { class: 'display sheettitle', text: s.name }),
      ...s.items.map((item, i) => {
        const glyph = typeof item.icon === 'function' ? item.icon(18) : icon[item.icon]?.(18) ?? null
        return h('button', { class: `sheetrow fs-menu-item${item.danger ? ' danger' : ''}`, key: `item:${item.id ?? i}`, onclick: () => { files.st.sheet = null; close?.redraw?.(); item.run(s.resource) } },
          glyph, item.sub ? h('div', { class: 'fs-words' }, h('div', { class: 'fs-name', text: item.label }), h('div', { class: 'fs-meta', text: item.sub })) : h('span', { text: item.label }))
      }),
    ]
  }
  if (s.kind === 'folder' || s.kind === 'resource') {
    const folderArchive = s.resource && isFolder(s.resource) && ['vault', 'spaces'].includes(s.resource.root) ? s.resource : null
    const archiveKey = folderArchive ? `${folderArchive.root}:${String(folderArchive.path ?? '').replace(/^\/+|\/+$/g, '')}` : null
    const archiveMatch = archiveKey && files.st.archive?.key === archiveKey ? files.st.archive : null
    const f = s.file === files.st.file ? s.file : null
    const inViewer = Boolean(s.viewer || s.side)
    const htmlPreview = f?.view === 'html' && f.mode === 'preview' && !f.metadataLoading && !f.metadataError
    const htmlActions = inViewer && htmlPreview
    const openTabUrl = htmlActions && f.liveUrl
      ? f.liveUrl
      : inViewer && f?.view === 'pdf' && f.pdfUrl
        ? f.pdfUrl
        : null
    const viewMode = f?.view === 'html'
      ? f.mode === 'edit' ? 'Preview' : 'View source'
      : s.side && f?.view === 'markdown' && !f.error && !f.loading && !f.owner
        ? f.mode === 'edit' ? 'Preview' : f.caps.write ? 'Edit' : 'View source'
        : null
    return [
      h('div', { class: 'display sheettitle', text: s.name }),
      htmlActions ? h('button', { class: 'sheetrow fs-menu-reload', type: 'button', disabled: f.liveLoading, onclick: () => { close(); files.loadLive(f) } }, icon.refresh(18), h('span', { text: 'Reload' })) : null,
      openTabUrl ? h('a', { class: 'sheetrow fs-menu-open', href: openTabUrl, target: '_blank', rel: 'noopener noreferrer', onclick: close }, icon.external(18), h('span', { text: 'Open in new tab' })) : null,
      ...(s.resource ? menuItems(files, s.resource, close) : []),
      !s.side && s.resource && !isFolder(s.resource) && files.side?.()?.available() ? h('button', { class: 'sheetrow', onclick: () => { const row = s.resource; files.st.sheet = null; files.side().openSide({ kind: 'file', root: row.root, path: row.path, row }) } }, icon.panelRight(18), 'Open to the side') : null,
      capsOf(s.resource).rename ? h('button', { class: 'sheetrow fs-menu-rename', onclick: () => files.beginRename(s.resource, s.renameSlot ?? 'row') }, icon.pencil(18), h('span', { text: 'Rename' })) : null,
      capsOf(s.resource).rename && !isFolder(s.resource) ? h('button', { class: 'sheetrow fs-menu-move', onclick: () => files.beginMove(s.resource) }, icon.folder(18), h('span', { text: 'Move…' })) : null,
      s.openFolder ? h('button', { class: 'sheetrow fs-menu-folder', onclick: () => { files.st.sheet = null; s.openFolder() } }, icon.folder(18), h('span', { text: 'Open folder' })) : null,
      viewMode ? h('button', { class: 'sheetrow fs-menu-source', onclick: () => { close(); files.setMode(viewMode === 'Preview' ? 'preview' : 'edit') } }, icon[viewMode === 'Preview' ? 'file' : viewMode === 'Edit' ? 'pencil' : 'code'](18), h('span', { text: viewMode })) : null,
      s.resource?.capabilities?.download ? h('a', { class: 'sheetrow fs-menu-download', href: downloadHref(s.resource.root, s.resource.path), download: s.name }, icon.send(18), h('span', { text: 'Download' })) : null,
      folderArchive ? h('button', { class: 'sheetrow fs-menu-download fs-menu-archive', type: 'button', disabled: Boolean(files.st.archive?.busy), onclick: async () => {
        const out = await files.downloadArchive(folderArchive.root, folderArchive.path ?? '')
        if (out.ok && files.st.sheet === s) { files.st.sheet = null; close.redraw?.() }
      } }, icon.send(18), h('span', { text: archiveMatch?.busy ? 'Preparing zip…' : 'Download as zip' })) : null,
      s.resource ? h('button', { class: 'sheetrow fs-menu-copy', disabled: !s.resource.shareLink, onclick: () => files.copyLink(s.resource) }, icon.link(18), h('span', { text: copyLinkLabel(s.resource) })) : null,
      archiveMatch?.error ? h('div', { class: 'listnotice inline', role: 'alert', text: archiveMatch.error }) : null,
      s.resource && files.st.notice ? h('div', { class: 'listnotice inline', role: 'status' }, h('span', { class: 'listnotice-text', text: files.st.notice }), askAgentButton({ message: files.st.notice, surface: 'files-notice', page: 'Files', inThread: false, variant: 'inline', compact: true })) : null,
      h(
        'button',
        { class: 'sheetrow fs-shortcuttoggle fs-pintoggle', onclick: () => { s.toggle(); files.st.sheet = null; close.redraw?.() } },
        icon.pin(18),
        h('div', { class: 'fs-words' }, h('div', { class: 'fs-name', text: s.on ? 'Unpin' : 'Pin' }), h('div', { class: 'fs-meta', text: s.on ? 'Remove from Pinned on Files home; the original stays.' : 'Keep in Pinned on your Files home.' })),
      ),
      s.kind === 'resource' && s.includeDelete && canDeleteFile(s.resource) ? h('button', { class: 'sheetrow fs-menu-delete danger', type: 'button', onclick: () => files.beginDelete(s.resource) }, icon.trash(18), h('span', { text: 'Delete' })) : null,
    ]
  }
  if (s.kind === 'add') {
    const row = (what, label, sub, tile) =>
      h(
        'button',
        { class: 'sheetrow', onclick: () => { files.st.sheet = { kind: 'name', what, name: '', error: '' }; close.redraw() } },
        h('div', { class: 'icon-tile', style: { background: tile[1], color: tile[2] } }, h('span', { text: tile[0] })),
        h('div', { class: 'fs-words' }, h('div', { class: 'fs-name', text: label }), h('div', { class: 'fs-meta', text: sub })),
      )
    return [
      h('div', { class: 'display sheettitle', text: 'Add to this folder' }),
      row('note', 'New note', 'A Markdown page', ['MD', 'var(--paper-card)', 'var(--paper-ink-2)']),
      row('text', 'New text file', 'Plain text', ['TXT', 'var(--paper-card)', 'var(--paper-ink-3)']),
      row('folder', 'New folder', 'Keep things together', ['▭', 'var(--paper-card)', 'var(--paper-ink-2)']),
      // The browser's chooser is in the sheet because a browser opens only one
      // that is on the page; it is never drawn.
      chooseUpload
        ? h(
            'button',
            { class: 'sheetrow fs-upload', onclick: chooseUpload },
            h('div', { class: 'icon-tile', style: { background: 'var(--paper-card)', color: 'var(--paper-ink-2)' } }, h('span', { text: '↑' })),
            h('div', { class: 'fs-words' }, h('div', { class: 'fs-name', text: 'Upload' }), h('div', { class: 'fs-meta', text: 'Photos, PDFs, anything from your phone' })),
          )
        : null,
      uploadChooser,
    ]
  }
  if (s.kind === 'upload') {
    const going = s.items.some((i) => i.state === 'pending' || i.state === 'uploading' || i.state === 'reconnecting')
    const failed = s.items.filter((i) => i.state === 'failed').length
    const cancelled = s.items.filter((i) => i.state === 'cancelled').length
    const hasResumable = s.items.some((i) => i.resumable)
    const relocated = s.items.some((i) => i.relocated || i.row?.relocated)
    const doneItems = s.items.filter((i) => i.state === 'done')
    const where = [ROOT_LOOK[s.root]?.name ?? s.root, ...splitPath(s.folder)].join(' / ')
    const title = going
      ? 'Uploading'
      : failed
        ? (failed === s.items.length ? 'Not uploaded' : `${failed} of ${s.items.length} not uploaded`)
        : cancelled === s.items.length
          ? 'Upload cancelled'
          : hasResumable
            ? 'It’s here'
            : 'Uploaded'
    const onlyResumableDone = !going && hasResumable && doneItems.length === 1 && failed === 0
    return [
      h('div', { class: 'display sheettitle', text: title }),
      h('div', { class: 'fs-sub', text: relocated ? 'Stored in Large files. It is kept on this server only: not backed up, not synced to your devices.' : `Into ${where}` }),
      ...s.items.map((item) => uploadRow(files, item, close)),
      going && hasResumable
        ? h('button', { class: 'pillbtn fs-uploaddone', type: 'button', text: 'Keep uploading in background', onclick: close })
        : null,
      onlyResumableDone
        ? h('div', { class: 'fs-actions fs-uploadfoot' },
            h('button', { class: 'pillbtn', type: 'button', text: 'Done', onclick: close }),
            h('button', { class: 'pillbtn primary', type: 'button', text: 'Open file', onclick: () => files.openUploaded(doneItems[0]) }))
        : going ? null : h('button', { class: 'primary fs-uploaddone', type: 'button', text: 'Done', onclick: close }),
    ]
  }
  if (s.kind === 'name') {
    const label = s.what === 'folder' ? 'New folder' : s.what === 'note' ? 'New note' : 'New text file'
    const ext = s.what === 'note' ? '.md' : s.what === 'text' ? '.txt' : ''
    const submit = () => {
      let name = (nameValue() ?? '').trim()
      if (ext && name && !extOf(name)) name += ext
      files.create(s.what === 'folder' ? 'folder' : 'file', name)
    }
    return [
      h('div', { class: 'display sheettitle', text: label }),
      h('div', { class: 'fs-sheetfield' }, nameField),
      s.error ? h('div', { class: 'banner banner-retry', role: 'alert', text: s.error }) : null,
      h('button', { class: 'primary', disabled: s.busy, text: s.busy ? 'Creating…' : 'Create', onclick: submit }),
    ]
  }
  if (s.kind === 'choose') {
    const more = s.total > s.candidates.length
    // A bare name can be a folder and a note at once, and a folder among the
    // candidates is drawn as the folder it is and opens as one.
    const anyFolder = s.candidates.some(isFolder)
    return [
      h('div', { class: 'display sheettitle', text: anyFolder ? 'Which one?' : 'Which file?' }),
      h('div', { class: 'fs-sub', text: `“${s.ref}” matches ${s.total} ${anyFolder ? 'places' : 'files'}${more ? `; the ${s.candidates.length} nearest the top are shown` : ''}.` }),
      ...s.candidates.map((m) =>
        h(
          'button',
          { class: 'sheetrow fs-candidate', key: `cand:${m.root}:${m.path}`, onclick: () => s.pick(m) },
          isFolder(m)
            ? h('div', { class: 'icon-tile fs-foldertile' }, icon.folder(18))
            : h('div', { class: 'icon-tile', style: { background: tileOf(m.name).bg, color: tileOf(m.name).fg } }, h('span', { text: tileOf(m.name).label })),
          h('div', { class: 'fs-words' }, h('div', { class: 'fs-name', text: m.name }), h('div', { class: 'fs-meta', text: [ROOT_LOOK[m.root]?.name ?? m.root, ...files.pathLabels(m.root, parentOf(m.path), m)].join(' / ') })),
        ),
      ),
      s.truncated ? h('div', { class: 'fs-quiet', text: 'The search was cut short; there may be others.' }) : null,
    ]
  }
  return null
}
