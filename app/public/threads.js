import { firstThreadLesson } from './first-use.js'
import { sendRequest, threadOutbox } from './thread-outbox.js'
import { createAgentDrafts } from './agent-drafts.js'
import { owner, isOwner } from './owner.js'
import { createCoreRegistry } from './core-registrations.js'
import { formatDateTime, formatCalendarDate } from './time.js'
import { menuSurface } from './menu-surface.js'
import { threadSelection } from './thread-selection.js'
import { threadIcons, threadGlyph, threadLocked, threadCanUnpin, threadPersona, threadSubtitle, threadActivity, threadIconState, listeningPulse, listeningRecipients, paintMention, LISTENING_INSET, listeningInset } from './thread-identity.js'
import { threadWaiting, replyChip, replyTimestamp, composerModel, mentionChoices as choicesForMention, backgroundCount, threadBackground, memberGenerating, replyHasContent, showReply, taskTitle, taskElapsed, jobStatus, jobActivity, jobElapsed, failedTurnInfo, providerLimitNotice, formatSystemLine } from './thread-experience.js'
import { createReplySteps, memberTakingTurn } from './thread-steps.js'
import { authorMarkers } from './thread-authors.js'
import { canReply, quoteLine, replyQuotes, replyGesture } from './thread-replies.js'
import { OPENING_MESSAGES, HISTORY_MESSAGES, openingContext, readingAnchor, restoreAnchor, mergeHistory, progressiveProse } from './thread-opening.js'
import { follower } from './follow.js'
import { layoutPixels, uiScale } from './scale.js'
import { modelPill, settingsRow, listHeading, personaGrid, rowTop, chatHeader, chatFrame, chatDock, agentProse, userBubble, messageFiles, replyImages, stepFold, thinkingLine, emptyConversation, panelHeader, settingsNav, selectionMark, createMessageState, sheetHandle } from './chat-ui.js'
import { authenticatedFetch as fetch, authExpired, failureSentence } from './auth.js'
import { createPermissionCards } from './permission-cards.js'
import { h, kept, blob, avatarLook, icon, dress } from './ui.js'
import { askAgentButton, errorBanner, formatErrorHandoffRows } from './error-handoff.js'
import { markdown, strip } from './markdown.js'
import { replyVisuals } from './reply-visuals.js'
import { stripVisualBlocks } from './visual-doc.js'
import { replyCards, renderCard } from './reply-cards.js'
import { stripCardBlocks, countClosedCards, receiptLabel, hasAgentMovedOn } from './card-doc.js'
import { splitCards, plainWords } from './market-card.js'
import { copyText } from './clipboard.js'
import { emptyState } from './empty-state.js'
import { agentLook, createAgents, when, providerGlyph } from './sessions.js'
import { recordFaceSlots } from './face-identity.js'
import { modelChoicesOf, effortsOf, effortFits, defaultsOf, modelLabel, modelTooltip, listedModelName, parseModelEffort, baseModelId, isVariantModel, resolveVariantModel, splitTurnModelAndEffort, stripEffortTag, providerDisplayName, PROVIDER_CHOICE_NOTE } from './providers.js'
import { providerMark } from './marks.js'
import { createLink } from './link.js'
import { readField, caretPoint, setMarkdown } from './compose.js'
import { applyThreadEvent, threadTurns, readThreadRecord, readThreadSummary, readThreadList, readAcceptedMessage, compareThreads, messageSegments, saidStepText, messageNumber, latestMessageId, firstMessageTitle, groupJoinNotices, withPending, withMarks, createdAgentId, placePermissions } from './thread-record.js'

const button = (text, onclick, props = {}) => h('button', { class: 'pillbtn', type: 'button', onclick, ...props }, text)
export function createThreads({ registry = createCoreRegistry(), linePending = () => false, updateBanner = () => null, headerActionPending = () => false, api, redraw, agents, changedAgent = () => {}, agentsReady = () => false, loadAgents = () => {}, providers = () => [], rail, nav, enter, leave, compose, openProfile, openSettings = null, openRef, address = () => {}, viewAddress = () => {}, archiveAddress = () => false, historyButton = () => null, visitId = () => null, messageState = createMessageState(), sidebar = null, renderText = markdown, marketCards = null, fixture = false, running = null, stepUI = null, dom = document, navigate = null, side = () => null, sidePanel = false, visible = () => true, listIsMain = () => true, missing = () => {} }) {

  // When a trailing review card sits below the messages inside `.msgcol`,
  // pinning to raw `scrollHeight` can push the newest message above the top of
  // the viewport (on a short screen, with a keyboard open, or with a tall card).
  // Clamp the pin target so the latest message always keeps room on screen.
  function threadPinTarget(pane, max) {
    const trailing = pane?.querySelector?.('.msgcol > [data-thread-trailing]')
    if (!trailing) return null
    let last = trailing.previousElementSibling
    while (last && !last.getBoundingClientRect?.().height) last = last.previousElementSibling
    if (!last || last.classList?.contains('tt-opening-note') || last.classList?.contains('tt-history')) return null
    const paneRect = pane.getBoundingClientRect()
    const msgRect = last.getBoundingClientRect()
    if (!paneRect.height || !msgRect.height) return null
    const dockInset = parseFloat(globalThis.getComputedStyle?.(pane)?.paddingBottom) || 0
    const visibleH = Math.max(0, pane.clientHeight - dockInset)
    if (!visibleH) return null
    const msgTop = pane.scrollTop + layoutPixels(msgRect.top - paneRect.top)
    const msgBottom = pane.scrollTop + layoutPixels(msgRect.bottom - paneRect.top)
    const msgH = msgBottom - msgTop
    const minBand = Math.min(180, visibleH * 0.55)
    const wantVisible = Math.min(visibleH - 16, Math.max(minBand, Math.min(msgH + 16, visibleH * 0.55)))
    const cap = Math.max(0, msgBottom - wantVisible)
    return Math.min(max, cap)
  }

  function isViewingBottomOrDraft(pane, o) {
    if (!o) return false
    if (o.atEnd !== false) return true
    if (!pane) return false
    const drafts = pane.querySelector?.('.agent-drafts')
    if (!drafts) return false
    const pr = pane.getBoundingClientRect(), dr = drafts.getBoundingClientRect()
    if (!pr.height || !dr.height) return false
    const dockInset = parseFloat(globalThis.getComputedStyle?.(pane)?.paddingBottom) || 0
    const visibleBottom = pr.bottom - dockInset * uiScale()
    return dr.top < visibleBottom && dr.bottom > pr.top
  }

  function pinToLatest(o) {
    o.atEnd = true
    o.focusDraftCard = null
    o.readingPosition = null
    o.openingBoundary = null
    o.replyAnchor = null
    o.landAt = null
    o.landing = false
    follow.send()
  }

  const follow = follower({ pinTarget: threadPinTarget })
  const elementId = id => sidePanel ? `side-${id}` : id
  const authors = authorMarkers()
  const selection = threadSelection({ dom })
  const gesture = replyGesture({ reply: startReply, reduced: () => globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches })
  const longMessages = messageState.long, openMessages = messageState.open
  const longSystemLines = new Set()
  const st = { available: false, checked: false, threads: [], open: null, error: '', loading: false, creating: false, query: '', fixture, manage: false,
    drafts: new Map(), refreshed: 0 }
  let transport = api, fixtureStream = null, fixtureAgents = null, fixtureProviders = null, runtimeAgents = null
  let outbox
  function connectOutbox() {
    if (outbox || st.fixture) return
    outbox = threadOutbox(api)
    outbox.listen((message, id) => {
      if (st.fixture) return
      if (message && st.open?.thread.id === id) {
        applyThreadEvent(st.open, { type: 'message.done', message, advanceCursor: false })
        receivedNote(st.open, message)
        watchSendEcho(st.open, message)
      }
      if (message) refreshList()
      redraw()
    })
  }
  if (!fixture && globalThis.indexedDB) connectOutbox()
  function pendingRows(o) {
    if (!outbox || st.fixture) return []
    return outbox.rows(o.thread.id).filter(item =>
      !o.messages.some(m => m.submission_id === item.body.submission_id))
  }
  const agentDraftController = createAgentDrafts({
    api: (...args) => transport(...args),
    redraw,
    made: agent => { changedAgent(agent); load({ quiet: true }) },
    askChanges: revision => {
      const o = st.open
      if (!o) return
      o.changingDraft = revision
      const field = compose.field()
      field.placeholder = changeDraftPrompt(o)
      field.focus({ preventScroll: true })
      o.focusReplyDraft = true
      redraw()
    },
    onToggle: (draft, expanded) => {
      const o = st.open
      if (!o) return
      if (expanded) {
        o.focusDraftCard = draft.draft
        o.readingPosition = null; o.openingBoundary = null; o.replyAnchor = null; o.landAt = null; o.landing = false
      } else {
        pinToLatest(o)
      }
    },
    onDismiss: (draft) => {
      const o = st.open
      if (!o) return
      if (o.changingDraft?.draft === draft.draft) o.changingDraft = null
      o.focusDraftCard = null
      if (isViewingBottomOrDraft(dom.querySelector?.('.tt-stream'), o)) pinToLatest(o)
    },
    onRevision: () => {
      const o = st.open
      if (!o) return
      if (isViewingBottomOrDraft(dom.querySelector?.('.tt-stream'), o)) pinToLatest(o)
    },
    renderText,
  })
  const agentDrafts = agentDraftController.st
  const loadAgentDrafts = () => agentDraftController.load(st.open?.thread.id)
  // The list stream only sends its agent catalog at connection time.
  function refreshCreationCards(messages) {
    if (!st.fixture && messages?.some(m => m.agent_created)) loadAgents()
  }
  let controller = null, threadLink = null, generation = 0, retry = null, retryOpening = null, listingRequest = 0
  let echoTimer = null, echoTarget = 0
  let awaitTimer = null, awaitDue = Infinity
  let returnTimer = null
  function clearReturn() { clearTimeout(returnTimer); returnTimer = null; st.returning = null }
  function clearEcho() { clearTimeout(echoTimer); echoTimer = null; echoTarget = 0 }
  function stopStream() {
    threadLink?.stop(); threadLink = null
    controller?.abort(); controller = null
    clearTimeout(retry); retry = null; retryOpening = null
    clearEcho()
  }
  function connectionNoticeState(failures = 1) {
    if (globalThis.navigator?.onLine === false) return { text: 'Offline — updates will resume when you’re back online.', down: true }
    if (failures >= 2) return { text: 'Can’t reach the server — still trying.', down: true }
    return { text: 'Reconnecting…', down: false }
  }
  function watchSendEcho(o, message) {
    if (!threadLink || !message?.id) return
    const target = messageNumber(message.id)
    if (!target || messageNumber(o.after) >= target) return
    clearEcho()
    echoTarget = target
    // The broker publishes `message.done` on the thread stream as it accepts
    // an HTTP send. If the stream is already down/stale, reconnect immediately;
    // otherwise resync if the echo doesn't arrive within a few seconds.
    if (threadLink.phase !== 'open' || threadLink.isStale()) {
      wakeOpen({ resync: true })
      return
    }
    const ticket = generation
    echoTimer = setTimeout(() => {
      echoTimer = null
      if (ticket !== generation || st.open !== o) return
      if (messageNumber(o.after) < target) wakeOpen({ resync: true })
    }, 3500)
  }
  const awaitingSince = new Map()
  const visits = new Map()
  const readingPlaces = new Map()
  let transferred = null
  let proseSerial = 0
  let listLink = null, fixtureListStream = null, stopFixtureList = null
  const removals = new Map()
  function cancelRemoval(id) {
    clearTimeout(removals.get(id)?.timer)
    removals.delete(id)
  }
  function confirmRemoval(id) {
    if (removals.has(id) || authExpired()) return
    const check = { absent: 0, timer: null }
    removals.set(id, check)
    const verify = async () => {
      try {
        // A removed event can reflect a transient host read. Confirm against
        // fresh, complete listings, including archives, without marking any
        // messages read (the newest-page thread GET would do that).
        const body = readThreadList(await transport('GET', '/threads?archived=1'))
        if (removals.get(id) !== check) return
        const row = body.threads.find((t) => t.id === id)
        if (row) { updateRow(row); redraw(); return }
        if (++check.absent === 2) {
          cancelRemoval(id)
          visits.delete(id)
          st.threads = st.threads.filter((t) => t.id !== id)
          listingRequest++
          if (st.open?.thread.id === id) {
            generation++; stopStream()
            Object.assign(st.open, { loading: false, refreshing: false, readFailed: true, connection: '', connectionDown: false, error: 'This thread was deleted.' })
            missing(id)
          }
          redraw(); return
        }
      } catch {
        // Failed or malformed reads say nothing about whether a thread exists.
        check.absent = 0
      }
      if (removals.get(id) !== check) return
      if (authExpired()) { cancelRemoval(id); return }
      check.timer = setTimeout(verify, 2500)
    }
    verify()
  }
  const archivePage = 50
  let archiveLimit = archivePage, archiveQuery = '', archiveObserver = null, archiveSentinel = null
  function showArchived(value, { focus = true } = {}) {
    const next = Boolean(value)
    if (Boolean(st.archived) === next) return
    st.archived = next; clearMenus(); archiveLimit = archivePage
    st.resetListScroll = true; if (focus) st.focusList = true
    redraw()
  }
  function moreArchived() { archiveLimit += archivePage; redraw() }
  // The shared field and composer, supplied by the app.
  const draft = {
    get value() { return compose.field().value }, set value(text) { compose.field().value = text },
    get selectionStart() { return readField(compose.field(), caretPoint(compose.field())).caret },
    focus: () => compose.field().focus(),
    setSelectionRange: (at) => setMarkdown(compose.field(), draft.value, at),
  }
  function mentionKey(e) {
    if (!st.mention) return false
    if (['ArrowDown', 'ArrowUp', 'Enter'].includes(e.key)) {
      const choices = mentionChoices(); e.preventDefault()
      if (e.key === 'Enter') { if (choices.length) insertMention(choices[st.mention.index ?? 0]) }
      else st.mention.index = ((st.mention.index ?? 0) + (e.key === 'ArrowDown' ? 1 : -1) + choices.length) % (choices.length || 1)
      redraw(); return true
    }
    if (e.key === 'Escape') { e.preventDefault(); st.mention = null; redraw(); return true }
    return false
  }
  document.addEventListener?.('focusout', (e) => {
    if (st.mention && e.target === compose.field() && !e.relatedTarget?.closest?.('.tt-mentions, .tt-mention-button')) { st.mention = null; redraw() }
  })
  document.addEventListener?.('selectionchange', () => { if (st.open && document.activeElement === compose.field()) leanFaces() })
  const title = h('input', { class: 'tt-rename', 'aria-label': 'Thread title', onblur: () => finishRename(), onkeydown: (e) => {
    if (e.key === 'Escape') { e.preventDefault(); st.open.renaming = false; st.open.focusRename = false; redraw() }
    if (e.key === 'Enter') { e.preventDefault(); finishRename() }
  } })
  function beginRename() {
    if (!st.open || st.open.patching || threadLocked(st.open.thread, 'rename')) return
    title.value = st.open.thread.title ?? ''; st.open.renaming = true; st.open.focusRename = true; redraw()
  }
  async function finishRename() {
    const o = st.open
    if (!o?.renaming || o.patching) return
    const value = title.value.trim()
    o.renaming = false
    if (value && value !== o.thread.title) await patch({ title: value })
    redraw()
  }
  const catalog = () => (fixtureAgents ?? runtimeAgents ?? agents()).filter(a => !a.archived)
  const look = (id) => avatarLook(agentLook(id, createAgents(catalog())))
  const name = (id) => isOwner(id) ? owner().name : catalog().find((a) => a.id === id)?.name ?? (id ? id[0].toUpperCase() + id.slice(1) : 'Nobody')
  const systemText = (text) => failureSentence(String(text).replace(/\[\[([^\]]+)\]\]/g, '$1').replace(/\b([\w-]+) brought in ([\w-]+)\b/g, (_, by, who) => `${name(by)} brought in ${name(who)}`))
  const avatar = (id, size = 36) => blob(look(id), { size, font: size * .4 })
  const collapsed = () => sidebar ? sidebar.collapsed() : Boolean(st.collapsed)
  const collapse = (value) => { if (sidebar) sidebar.set(value); else { st.collapsed = value; redraw() } }
  const activityOptions = (thread) => ({ pending: st.open?.thread.id === thread.id ? [...st.open.permissions.values()] : [], resident: (id) => running?.forMember(thread.id, id), isAgent: (id) => catalog().some((a) => a.id === id) })
  const threadFace = (thread, size = 40) => {
    // The open thread may receive a member update before the list stream does.
    if (st.open?.thread.id === thread.id) thread = st.open.thread
    const persona = threadPersona(thread)
    const state = threadIconState(thread, activityOptions(thread))
    const face = persona ? avatar(persona, size) : h('span', { class: 'thread-tile' }, threadGlyph(threadLocked(thread, 'icon') ? null : thread.icon, Math.round(size * .5)))
    face.className += ' tt-thread-icon'
    face.setAttribute('data-icon-state', state.kind)
    face.setAttribute('role', 'img')
    face.setAttribute('aria-label', `${thread.title || 'New thread'} · ${threadSubtitle(thread, name, activityOptions(thread))}`)
    dress(face, { width: `${size}px`, height: `${size}px`, fontSize: `${size * (persona ? .4 : .45)}px`, '--tt-icon-tone': state.persona ? look(state.persona).color : 'var(--paper-ink-3)' })
    if (state.kind !== 'rest') face.append(h('span', { class: `tt-icon-layer tt-icon-${state.kind}`, 'aria-hidden': 'true' }))
    return face
  }
  const round = (label, glyph, action, props = {}) => button(glyph, action, { class: 'iconbtn', title: label, 'aria-label': label, ...props })
  const backgroundBadge = (record) => {
    const n = backgroundCount(record), label = `${n} background ${n === 1 ? 'task' : 'tasks'}`
    return n ? h('span', { class: 'srow-bg', role: 'img', title: label, 'aria-label': label, text: String(n) }) : null
  }
  const path = (id) => `/threads/${encodeURIComponent(id)}`
  const identityOf = (row) => JSON.stringify([row.title, row.default, row.icon, row.pinned, row.archived,
    row.members.map((m) => [m.persona, m.engine, m.model, m.effort ?? null]).sort((a, b) => a[0].localeCompare(b[0]))])
  function updateRow(row) {
    readThreadSummary(row)
    cancelRemoval(row.id)
    const o = st.open?.thread.id === row.id ? st.open : null
    if (o?.patching) { o.streamSummary = row; o.streamIdentities?.add(identityOf(row)); return }
    // HTTP may settle before an older SSE row is delivered. Wait for this
    // connection's ordered acknowledgement before accepting another identity.
    if (o?.summaryBarrier && identityOf(row) !== o.summaryBarrier) return
    if (o) o.summaryBarrier = null
    const at = st.threads.findIndex((t) => t.id === row.id)
    if (at < 0) st.threads.push(row); else st.threads[at] = row
    st.threads.sort(compareThreads)
    if (st.open?.thread.id === row.id) {
      if (st.open.loading) st.open.latestSummary = row
      else st.open.thread = row
    }
  }
  function listEvent(e) {
    if (e.type === 'threads.snapshot') {
      const body = readThreadList(e)
      for (const row of body.threads) cancelRemoval(row.id)
      st.threads = body.threads.sort(compareThreads); runtimeAgents = body.agents
      recordFaceSlots(body.agents)
      st.listRetryAt = 0; st.listSnapshot = true; st.listLive = true; st.available = true; st.checked = true
      const current = st.open && body.threads.find((t) => t.id === st.open.thread.id)
      if (current) { st.open.summaryBarrier = null; updateRow(current) }
    } else if (e.type === 'thread.changed' && e.summary) updateRow(e.summary)
    else if (e.type === 'card.updated') {
      if (st.open && (!e.thread || e.thread === st.open.thread.id)) {
        applyThreadEvent(st.open, e)
        redraw()
      }
      registry.emit('card.updated', e)
      return
    }
    else if (e.type === 'update.whats_new') {
      registry.emit('update.whats_new', e)
      return
    }
    else if (e.type === 'thread.removed') {
      if (typeof e.thread === 'string') confirmRemoval(e.thread)
    } else return
    listingRequest++; redraw()
  }
  function stopList() {
    for (const id of removals.keys()) cancelRemoval(id)
    listLink?.stop(); listLink = null; stopFixtureList?.(); stopFixtureList = null
    st.listLive = false; st.listSnapshot = false
  }
  function ensureList() {
    if (authExpired() || !st.available || Date.now() < (st.listRetryAt ?? 0)) return
    if (fixtureListStream) { if (!stopFixtureList) stopFixtureList = fixtureListStream(listEvent); return }
    if (listLink && listLink.phase !== 'stopped') return
    listLink = createLink({ href: () => '/api/threads/events?archived=1',
      fetchImpl: async (...args) => {
        const res = await fetch(...args)
        if ([404, 405].includes(res.status)) { listLink?.stop(); listLink = null; st.listLive = false; st.listRetryAt = Date.now() + 15000 }
        return res
      },
      onEvent: listEvent,
      onPhase: (phase) => { if (phase !== 'open') { st.listLive = false; st.listSnapshot = false }; redraw() },
    })
    listLink.start().catch(() => {})
  }
  function refreshList() { if (!st.listLive) return load({ quiet: true }) }
  async function load({ quiet = false } = {}) {
    const ticket = ++listingRequest
    st.loading = true
    try {
      const body = readThreadList(await transport('GET', '/threads?archived=1'))
      if (ticket !== listingRequest) return
      for (const row of body.threads) cancelRemoval(row.id)
      if (Array.isArray(body.agents)) { runtimeAgents = body.agents; recordFaceSlots(body.agents) }
      st.threads = body.threads.sort(compareThreads); st.available = true; st.error = ''; ensureList()
      // A list request can predate a PATCH; it never overwrites the open record.
    } catch (error) {
      if (ticket !== listingRequest) return
      if (!quiet) st.error = error.message
    } finally { st.checked = true; st.loading = false; st.refreshed = Date.now(); redraw() }
  }
  async function preview() {
    close(); stopList()
    const { createThreadFixture } = await import('./threads-fixture.js')
    const f = createThreadFixture()
    transport = f.api; fixtureStream = f.subscribe; fixtureListStream = f.subscribeList; fixtureAgents = f.agents; fixtureProviders = f.providers
    st.fixture = true; st.available = false; st.threads = []; st.error = ''; st.drafts.clear()
    visits.clear()
    enter(); await load()
  }
  function exitPreview() {
    close(); stopList(); transport = api; fixtureStream = null; fixtureListStream = null; fixtureAgents = null; fixtureProviders = null
    st.fixture = false; st.available = false; st.threads = []; st.drafts.clear()
    visits.clear(); readingPlaces.clear()
    leave(); load()
  }
  function close({ navigate = true } = {}) {
    st.personaMenu = null
    if (st.pluginSurface && st.pluginSurface.scope !== 'list') st.pluginSurface = null
    if (st.open) st.open.branch = null
    gesture.reset()
    const pane = dom.querySelector?.('.tt-stream')
    authors.disconnect()
    clearTimeout(awaitTimer); awaitTimer = null; awaitingSince.clear()
    clearTaskTimers(st.open)
    clearTimeout(st.open?.replyHighlightTimer)
    clearTimeout(st.open?.copyMessageTimer)
    clearListeningTimers(st.open)
    follow.watch(null)
    if (!st.open) return
    const o = st.open, id = o.thread.id
    const drop = unsentHere(o) && transferred !== id
    if (!o.readFailed && o.messages.length) {
      const place = { anchor: readingAnchor(pane) ?? o.readingPosition, atEnd: o.atEnd !== false }
      if (o.visitId != null) readingPlaces.set(o.visitId, { id, ...place })
      visits.delete(id)
      const keptUnread = Number(o.thread?.unread ?? 0) > 0 ? o.openingUnread : 0
      visits.set(id, { messages: o.messages.filter((m) => !m.streaming).map(({ steps, ...message }) => message), has_more: o.has_more, thread: o.thread,
        ...place, unread: keptUnread, firstUnseen: keptUnread > 0 ? o.firstUnseen : null, proseCache: o.prose?.cache })
    } else if (!o.readFailed && !o.loading) visits.delete(id)
    o.replySteps?.stop()
    o.readingObserver?.disconnect()
    o.prose?.stop()
    saveCompose()
    if (transferred === id) {
      for (const drafts of [st.drafts, visits]) drafts.delete(id)
      transferred = null
    }
    compose.field().__paintMention = null
    compose.leave()
    generation++; stopStream()
    cards.questionDrafts.clear()
    st.open = null; st.manage = false; st.mention = null; draft.value = ''
    clearReturn()
    if (!st.wide) {
      st.returning = id
      returnTimer = setTimeout(() => { clearReturn(); redraw() }, 1000)
    }
    if (navigate && !st.fixture) address(null)
    if (drop) dropUnsent(id)
  }
  // On leaving a new thread, discard it only if its messages, draft, attachments and extension drafts are empty.
  function unsentHere(o) {
    return Boolean(o?.madeHere && !o.creating && !o.createFailed && !o.sending && !o.readFailed && !pendingRows(o).length
      && !o.messages.some((m) => m.kind !== 'system') && !draft.value.trim() && !compose.files().length && !dirty())
  }
  function dropUnsent(id) {
    st.threads = st.threads.filter((t) => t.id !== id); listingRequest++
    for (const kept of [st.drafts, visits]) kept.delete(id)
    transport('DELETE', path(id) + '?empty=1').catch(() => refreshList())
  }
  if (!fixture && !sidePanel) globalThis.addEventListener?.('pagehide', () => {
    const o = st.open
    if (unsentHere(o)) globalThis.fetch?.(`/api${path(o.thread.id)}?empty=1`, { method: 'DELETE', keepalive: true, credentials: 'same-origin' })?.catch?.(() => {})
  })
  async function open(id, { push = true, listing = null, routed = false, message = null, focusMessage = false } = {}) {
    if (navigate && !routed) return navigate({ kind: 'thread', id, push, listing, message, focusMessage })
    close({ navigate: false }); enter({ kind: 'thread', id })
    clearReturn()
    const ticket = generation
    const savedVisit = visits.get(id), summary = st.threads.find((t) => t.id === id)
    st.open = { thread: summary ?? savedVisit?.thread ?? { id, title: 'Opening…', members: [] }, messages: savedVisit?.messages.slice() ?? [], loading: !savedVisit,
      openingUnread: summary?.unread ?? savedVisit?.unread ?? 0, firstUnseen: summary ? null : savedVisit?.firstUnseen ?? null,
      savedAnchor: savedVisit?.atEnd === false ? savedVisit.anchor : null, landing: !savedVisit,
      atEnd: savedVisit ? savedVisit.atEnd : !(summary?.unread > 0), refreshing: true,
      typing: new Set(), permissions: new Map(), after: null, steps: new Map(), has_more: savedVisit?.has_more ?? false,
    }
    const o = st.open
    if (message) Object.assign(o, { replyJump: message, replyJumpFocus: focusMessage, jumpKind: 'quote', savedAnchor: null, landing: false, atEnd: false })
    if (push && !st.fixture) address(id)
    attachReplySteps(st.open)
    attachProse(o, savedVisit?.proseCache)
    attachQuotes(o)
    o.replyTo = st.drafts.get(id)?.replyTo ?? null
    draft.value = st.drafts.get(id)?.text ?? summary?.draft ?? ''
    compose.restore(st.drafts.get(id)?.attachments ?? [])
    // Opening a thread on desktop is a direct invitation to continue typing.
    // Keep the request pending while the opening read leaves the composer
    // disabled; afterRender applies it once the field is usable.
    if (!focusMessage && !globalThis.matchMedia?.('(pointer: coarse)')?.matches) {
      o.focusComposer = true
      o.focusComposerOrigin = dom.activeElement ?? globalThis.document?.activeElement
    }
    redraw()
    if (!st.fixture) agentDraftController.load(id)
    await readOpening(id, ticket, o, { savedVisit, summary, listing })
  }
  async function readOpening(id, ticket, o, { savedVisit, summary, listing }, attempts = 1) {
    try {
      // A cold/deep-linked open needs the same pre-read count and agent catalog
      // as a row tap. The newest-page GET clears the host's count.
      if (!summary && (listing || !st.checked)) {
        await (listing ?? load({ quiet: true }))
        if (ticket !== generation) return
        const listed = st.threads.find((t) => t.id === id)
        if (listed) { o.thread = listed; o.openingUnread = listed.unread ?? 0; if (!savedVisit && !o.replyJump) o.atEnd = !(o.openingUnread > 0) }
        redraw()
      }
      const body = readThreadRecord(await transport('GET', `${path(id)}?limit=${OPENING_MESSAGES}`), id)
      if (ticket !== generation) {
        if (body.thread && st.threads.some((t) => t.id === id)) { updateRow(body.thread); redraw() }
        return
      }
      retryOpening = null
      cancelRemoval(id)
      const previous = o.messages, known = new Map(previous.map((m) => [m.id, m])), first = body.messages.findIndex((m) => known.has(m.id))
      // A revisit can span more than one latest page. Fill a gap in the
      // background before joining the saved history to this fresh tail.
      o.gapBefore = previous.length && body.has_more && first < 0 ? body.messages[0]?.id : null
      // Live replies keep their start positions, so completion IDs may be
      // interleaved in a cached visit. Retain only IDs outside the fresh tail
      // before adopting the host's durable order; slicing at an overlap can
      // otherwise keep a second copy of a reply that completed later.
      const freshIds = new Set(body.messages.map((m) => m.id))
      const retained = previous.filter((m) => !freshIds.has(m.id))
      const messages = body.messages.length ? [...retained, ...body.messages.map((fresh) => {
        const m = known.get(fresh.id)
        // A visible cached reply can finish its lazy read while this tail GET
        // is in flight. Keep that enrichment when the durable reply agrees.
        return { ...fresh, ...(m?.viewKey ? { viewKey: m.viewKey } : {}),
          ...(fresh.steps == null && m?.steps && fresh.text === m.text && fresh.author === m.author ? { steps: m.steps } : {}) }
      })] : []
      Object.assign(o, body, { messages, has_more: retained.length && messages.length ? savedVisit.has_more : body.has_more,
        loading: false, refreshing: false, connection: '', connectionDown: false, after: latestMessageId(body.messages, body.latest_id) })
      refreshCreationCards(messages)
      const latestOwner = messages.findLast(m => isOwner(m.author))
      if (!o.thread.default && latestOwner?.unaddressed && !messages.some(m => m.answer_for === latestOwner.id)) {
        o.note ??= { id: latestOwner.id, teach: false }
      }
      readJobs(o, body.thread)
      // A broker-created opening survives reloads and other devices. An edited
      // page-local draft, including an intentionally empty one, takes priority.
      if (!st.drafts.has(id)) {
        draft.value = typeof body.thread.draft === 'string' ? body.thread.draft : ''
        o.replyTo = body.draft_reply ?? null
      }
      o.firstUnseen = body.first_unseen_message_id ?? o.firstUnseen
      updateOpening(o)
      if (st.open.latestSummary) {
        const latest = st.open.latestSummary
        delete st.open.latestSummary
        if (body.thread.unread === 0 && latest.unread > 0 && latest.last?.at === body.thread.last?.at) updateRow(body.thread)
        else st.open.thread = latest
      } else {
        updateRow(body.thread)
      }
      applyThreadEvent(o, { type: 'thread.snapshot', turns: threadTurns(body), card_states: body.card_states, pending_cards: body.pending_cards })
      for (const p of body.pending_permissions ?? []) applyThreadEvent(st.open, { ...p, type: 'broker.permission_request' })
      // The broker replays completions after this ID, including a reply that
      // arrived between the page read and stream attachment.
      connect(id, ticket, (e) => event(e, ticket))
    } catch (error) {
      if (ticket === generation && !authExpired()) {
        if (!error.status || [404, 408, 429].includes(error.status) || error.status >= 500) {
          if (error.status === 404) confirmRemoval(id)
          const notice = connectionNoticeState(attempts)
          o.connection = notice.text
          o.connectionDown = notice.down
          retryOpening = () => readOpening(id, ticket, o, { savedVisit, summary, listing }, attempts + 1)
          retry = setTimeout(() => {
            if (ticket === generation) {
              const run = retryOpening
              retryOpening = null
              run?.()
            }
          }, 2500)
        } else {
          o.loading = false; o.refreshing = false; o.readFailed = true; o.error = error.message
        }
      }
    }
    redraw()
  }
  function attachProse(o, cache) {
    o.prose = progressiveProse({
      cache,
      // A newly formatted node must replace its plain node, rather than lend
      // its children to it: this cache keeps the actual node across redraws.
      plain: (text, key, media) => {
        const plain = stripCardBlocks(stripVisualBlocks(media?.pictures ? media.pictures.words(text) : text))
        return h('div', { key: `prose:${++proseSerial}`, class: 'tt-prose-content tt-prose-plain', 'data-prose-pending': key, text: plain })
      },
      build: (text, media) => h('div', { key: `prose:${++proseSerial}`, class: 'tt-prose-content' }, ...mentionMarkdown(text, media?.pictures ?? null, media?.visuals ?? null, media?.cards ?? null)),
      changed: (format) => { if (st.open !== o) return; rememberReading(o); format(); redraw() },
    })
  }
  function attachQuotes(o) {
    o.quotes = replyQuotes({ read: (before) => transportHistory(o, before),
      active: () => st.open === o, changed: () => { if (st.open === o) { rememberReading(o); redraw() } } })
  }
  async function transportHistory(o, before) {
    return readThreadRecord(await transport('GET', `${path(o.thread.id)}?before=${encodeURIComponent(before)}&limit=${HISTORY_MESSAGES}`), o.thread.id)
  }
  function updateOpening(o) {
    const knownAgents = [...catalog(), ...o.thread.members.map((m) => ({ id: m.persona }))]
    const context = openingContext(o.messages, knownAgents, o.openingUnread, o.firstUnseen)
    if (!o.firstUnseen && context.unseen) o.firstUnseen = context.unseen
    o.needsContext = o.has_more && context.needsEarlier
    if (!o.firstUnseen && !o.has_more && o.openingUnread > 0) o.firstUnseen = o.messages.find((m) => m.kind !== 'system' && knownAgents.some((a) => a.id === m.author))?.id
    if (o.landing && !o.savedAnchor && o.firstUnseen) { o.landAt = o.firstUnseen; o.atEnd = false }
  }
  function attachReplySteps(o) {
    const id = o.thread.id
    o.replySteps = createReplySteps({ read: (message) => transport('GET', `${path(id)}/steps?message=${encodeURIComponent(message)}`),
      changed: (message, state) => {
        if (st.open !== o) return
        const row = o.messages.find((m) => m.id === message)
        if (row && state.entry) {
          rememberReading(o)
          row.steps = state.entry.steps
          row.model ??= state.entry.model
          row.effort ??= state.entry.effort
          messageSegments(row).forEach((part, index) => { if (part.steps && o.didOpen?.has(`${row.viewKey ?? row.id}:${index}`)) stepUI?.reveal(part.steps) })
        }
        redraw()
      } })
  }
  function connect(id, ticket, deliver) {
    stopStream()
    const after = () => st.open?.after ?? 'm0'
    if (fixtureStream) {
      controller = new AbortController()
      const stop = fixtureStream(id, deliver, after())
      controller.signal.addEventListener('abort', stop)
      return
    }
    // Reconnect only from completed message IDs; a GET here would mark
    // unseen replies read even while the person is browsing earlier pages.
    threadLink = createLink({
      href: () => `/api${path(id)}/events?after=${encodeURIComponent(after())}`,
      stopOn404: false,
      watchdog: true,
      fetchImpl: async (...args) => {
        const res = await fetch(...args)
        if (res.status === 404 && ticket === generation) confirmRemoval(id)
        return res
      },
      onEvent: (e) => {
        if (ticket !== generation) return
        if (st.open) { st.open.connection = ''; st.open.connectionDown = false }
        deliver(e)
      },
      onPhase: (phase, _detail, info = {}) => {
        if (ticket !== generation || !st.open || authExpired()) return
        if (phase === 'open') {
          if (st.open.connection || st.open.connectionDown) {
            st.open.connection = ''
            st.open.connectionDown = false
            redraw()
          }
        } else if (phase === 'retrying') {
          const notice = connectionNoticeState(info.attempt ?? 1)
          st.open.connection = notice.text
          st.open.connectionDown = notice.down
          redraw()
        }
      },
    })
    threadLink.start().catch(() => {})
  }
  function wakeOpen({ resync = false, backoff = true, manual = false } = {}) {
    if (authExpired() || !st.open || st.open.readFailed || st.open.creating || st.open.createFailed || st.fixture) return false
    if (manual) {
      st.open.connection = 'Reconnecting…'
      st.open.connectionDown = false
      redraw()
    }
    if (retryOpening) {
      if (!backoff && !resync) return false
      clearTimeout(retry); retry = null
      const run = retryOpening; retryOpening = null
      run()
      return true
    }
    if (!threadLink) return false
    if (threadLink.phase === 'stopped') return threadLink.restart()
    return threadLink.wake({ force: resync, backoff })
  }
  function offline() {
    if (!st.open || st.open.readFailed || st.open.creating || st.open.createFailed || st.fixture) return
    st.open.connection = 'Offline — updates will resume when you’re back online.'
    st.open.connectionDown = true
    redraw()
  }
  function event(e, ticket) {
    const o = st.open
    if (!o || ticket !== generation) return
    if (['thread.snapshot', 'members', 'turn.started', 'turn.step', 'turn.waiting', 'turn.mark', 'turn.finished', 'message.delta', 'message.done', 'broker.user_message'].includes(e.type)) cancelRemoval(o.thread.id)
    if (e.type === 'turn.started') awaitingSince.delete(e.persona)
    if (['thread.snapshot', 'members', 'turn.started', 'turn.step', 'turn.waiting', 'turn.mark', 'turn.finished', 'message.delta', 'message.done'].includes(e.type)) o.eventVersion = (o.eventVersion ?? 0) + 1
    const wasNewMessage = e.type === 'message.done' && Boolean(e.message?.id) && !o.messages.some(m => m.id === e.message.id)
    const shouldCollapseDrafts = e.type === 'turn.started' || e.type === 'broker.user_message' || (wasNewMessage && e.message?.kind !== 'system')
    if (shouldCollapseDrafts && agentDrafts.expanded.size) {
      const keepInView = isViewingBottomOrDraft(dom.querySelector?.('.tt-stream'), o)
      agentDraftController.collapseAll()
      o.focusDraftCard = null
      if (keepInView) pinToLatest(o)
    }
    if (e.type !== 'thread.changed') applyThreadEvent(o, e)
    else if (!st.listLive && e.summary?.id === o.thread.id) updateRow(e.summary)
    registry.emit('thread.event', { thread: o.thread, event: e })
    if (e.type === 'card.updated') registry.emit('card.updated', e)
    if (e.type === 'message.done' || e.type === 'broker.user_message') registry.emit('message.arrived', { thread: o.thread, event: e })
    if (e.type === 'turn.finished') { registry.emit('turn.ended', { thread: o.thread, event: e }); if (!st.fixture) agentDraftController.load(o.thread.id) }
    if (e.type === 'turn.started') registry.emit('turn.started', { thread: o.thread, event: e })
    if (e.type === 'broker.permission_resolved') forgetAnswers(o, e.request_id)
    if (e.type === 'turn.finished' && o.deleteBlocked === o.error) { o.error = ''; o.deleteBlocked = null }
    if (e.type === 'message.done') {
      if (echoTarget && messageNumber(o.after) >= echoTarget) clearEcho()
      receivedNote(o, e.message)
      refreshList(); if (o.atEnd !== false) markRead(o)
      if (!st.fixture && createdAgentId(e.message)) loadAgents()
      if (!st.fixture && e.message?.kind === 'system') agentDraftController.load(o.thread.id)
      if (!st.listLive && e.message?.kind === 'system' && o.typing.size) refreshTurn(o, e.message.id, o.eventVersion)
    }
    redraw()
  }
  async function refreshTurn(o, before, version) {
    // Failed turns end with a system message, with no turn.finished event.
    // Read the host's active turn without triggering the GET read mark.
    try {
      const body = readThreadRecord(await transport('GET', `${path(o.thread.id)}?before=${encodeURIComponent(before)}&limit=1`), o.thread.id)
      if (st.open !== o || o.eventVersion !== version) return
      applyThreadEvent(o, { type: 'thread.snapshot', turns: threadTurns(body), members: body.thread.members })
      redraw()
    } catch { /* Keep the known turn until a later snapshot can settle it. */ }
  }
  function saveCompose() {
    if (st.open) st.drafts.set(st.open.thread.id, { text: draft.value, attachments: compose.files(), replyTo: st.open.replyTo })
  }
  function transferTo(target, id) {
    const o = st.open
    if (o?.thread.id === id) {
      saveCompose()
      if (!o.readFailed && o.messages.length) target.receiveVisit(id, {
        messages: o.messages.filter(message => !message.streaming).map(({ steps, ...message }) => message),
        has_more: o.has_more, thread: o.thread, anchor: readingAnchor(dom.querySelector('.tt-stream')) ?? o.readingPosition,
        atEnd: o.atEnd !== false, unread: o.openingUnread, firstUnseen: o.firstUnseen,
      })
      transferred = id
    }
    if (st.drafts.has(id)) target.st.drafts.set(id, st.drafts.get(id))
  }
  function beginBranch(message) {
    if (!st.open || !canReply(message) || st.open.branch) return
    st.open.branch = message
    redraw()
  }
  function closeBranch() {
    if (st.open) st.open.branch = null
    redraw()
  }
  function branchPanel() {
    const o = st.open, message = o?.branch
    if (!message) return null
    const active = new Set(catalog().map((agent) => agent.id))
    const people = [...new Set([o.thread.default, ...o.thread.members.map((m) => m.persona), ...active])].filter((id) => active.has(id))
    const source = { ...message, thread: o.thread.id, title: o.thread.title }
    return menuSurface(h('section', { key: `branch:${message.id}`, class: 'tt-branch-panel', role: 'dialog', 'aria-modal': 'true' },
      people.length ? h('div', { class: 'tt-branch-people', role: 'group', 'aria-label': 'Choose an agent for the new thread' },
        ...people.map((id) => button([avatar(id, 42), h('span', { text: name(id) })], () => create(id, { source }),
          { class: 'tt-branch-person', 'aria-label': name(id) })))
        : h('p', { class: 'muted', text: 'No agents are available.' })),
    { title: 'New thread with', width: 420, anchor: `[data-message-id=${JSON.stringify(message.id)}] .tt-footer-branch`, close: closeBranch })
  }
  async function followThreadLink(e, link) {
    if (e.altKey && side()?.available()) {
      e.preventDefault(); side().openSide({ kind: 'thread', id: link.thread, message: link.message, focusMessage: true }); return
    }
    if (e.button > 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
    e.preventDefault()
    await open(link.thread, { message: link.message, focusMessage: true })
  }
  function create(persona = null, options = {}) {
    if (st.creating) return
    close({ navigate: false }); enter({ kind: 'thread', id: 'new-thread' }); st.creating = true; st.error = ''
    const ticket = generation
    const o = st.open = { thread: { id: 'new-thread', title: 'New thread', default: persona, members: persona ? [{ persona, engine: null }] : [] },
      messages: [], loading: false, creating: true, typing: new Set(), permissions: new Map(), steps: new Map(),
      replyTo: options.source ?? null,
      promptTitle: options.promptTitle ?? null, promptBody: options.promptBody ?? null, promptPlaceholder: options.placeholder ?? null }
    // Pre-fill the composer and leave sending to the person.
    if (typeof options.draft === 'string' && options.draft) {
      draft.value = options.draft
      o.focusDraftEnd = true
    } else o.focusDraft = true
    redraw()
    const source = options.source
    return transport('POST', source ? `${path(source.thread)}/branch` : '/threads',
      source ? { persona, message: source.id } : persona ? { persona } : {}).then((body) => {
      const thread = readThreadSummary(body)
      // Left before it was made: nothing can have been sent, so it goes.
      if (ticket !== generation) { transport('DELETE', path(thread.id)).catch(() => {}).finally(() => refreshList()); return }
      if (source && !body.draft_reply) throw new Error('The runtime hasn’t opened a branch composer. Try again after it updates.')
      if (source && o.replyTo) o.replyTo = body.draft_reply
      const active = dom.activeElement ?? globalThis.document?.activeElement
      const field = compose.field()
      const caret = active === field ? { start: draft.selectionStart } : null
      o.thread = thread; o.creating = false; o.madeHere = true; o.ordered_submissions = thread.ordered_submissions
      // Replacing `new-thread` with the real id remounts the thread key, which
      // drops focus and scroll on the kept composer field. Restore both if the
      // person hasn't moved focus elsewhere.
      if (!active || active === dom.body || active === field || !active.isConnected) {
        if (caret) o.focusDraftSelection = caret
        if (o.focusDraftEnd) o.focusDraftEnd = true
        else o.focusDraft = true
      }
      attachReplySteps(o)
      attachProse(o); if (!st.fixture) address(thread.id)
      attachQuotes(o)
      st.threads = [thread, ...st.threads.filter((t) => t.id !== thread.id)]
      connect(thread.id, ticket, (e) => event(e, ticket))
    }).catch((e) => {
      if (ticket !== generation) return
      o.error = !persona && e.status === 400 ? 'Starting a thread without a default needs a runtime update. You can still start one with an agent.' : failureSentence(e.message); o.createFailed = true; o.creating = false
    }).finally(() => { st.creating = false; redraw() })
  }
  function patch(body) {
    const o = st.open
    if (!o || o.creating || o.createFailed) return Promise.resolve(false)
    const pending = (o.patchTail ?? Promise.resolve()).then(() => writePatch(o, body))
    o.patchTail = pending.catch(() => false)
    return pending
  }
  async function writePatch(o, body) {
    o.patching = true; o.streamIdentities = new Set(); o.error = ''; redraw()
    try {
      const answer = await transport('PATCH', path(o.thread.id), body)
      const record = readThreadSummary(answer)
      if (record.id !== o.thread.id) throw new Error('The runtime answered for a different thread.')
      const acknowledged = o.streamIdentities.has(identityOf(record))
      o.thread = acknowledged ? o.streamSummary ?? record : record
      o.summaryBarrier = acknowledged ? null : identityOf(record)
      delete o.streamSummary; delete o.streamIdentities
      const unsupported = ['title', 'default', 'icon', 'pinned', 'archived'].some((key) => Object.hasOwn(body, key) && (record[key] ?? null) !== body[key])
        || ['model', 'engine', 'effort'].some((field) => Object.entries(body[field] ?? {}).some(([persona, value]) => (field === 'engine' ? engineOverride(record.members.find((m) => m.persona === persona))
          : record.members.find((m) => m.persona === persona)?.[field]) !== value))
      if (unsupported) throw new Error('This runtime hasn’t applied that change. It may need an update; your thread is still here.')
      listingRequest++
      st.threads = st.threads.map((t) => t.id === o.thread.id ? o.thread : t); return true
    } catch (e) { o.error = e.message; return false } finally {
      o.patching = false
      if (o.streamSummary && !o.readFailed) {
        if (o.streamIdentities?.has(o.summaryBarrier)) o.summaryBarrier = null
        updateRow(o.streamSummary)
      }
      delete o.streamSummary; delete o.streamIdentities
      redraw()
    }
  }
  async function send() {
    const o = st.open, text = draft.value.trim(), attachments = compose.files()
    if (!o || (!text && (o.replyTo?.thread || !attachments.length)) || o.sending || o.loading || o.refreshing || o.readFailed || o.creating || o.createFailed || compose.busy()) return
    const cleanTitle = o.thread.title === 'New thread' && !o.messages.some((m) => m.kind !== 'system') && /^\s*@/u.test(text) ? firstMessageTitle(text) : null
    o.listenerSendingUntil = Date.now() + 260
    clearTimeout(o.listenerSendTimer)
    o.listenerSendTimer = setTimeout(() => { if (st.open === o) redraw() }, 260)
    const reply_to = o.replyTo?.id, reply_thread = o.replyTo?.thread
    const reference = reply_to ? { reply_to, ...(reply_thread ? { reply_thread } : {}) } : {}
    if (o.ordered_submissions && !st.fixture) {
      o.sending = true
      o.error = ''
      try {
        connectOutbox()
        const body = { submission_id: crypto.randomUUID(), text,
          ...reference,
          ...(attachments.length ? { attachments: attachments.map(f => f.path) } : {}) }
        await outbox.add(o.thread.id, body, attachments, o.replyTo ?? null)
        st.drafts.delete(o.thread.id)
        if (st.open === o) {
          o.replyTo = null; o.changingDraft = null; draft.value = ''; compose.clear(); st.mention = null
          agentDraftController.collapseAll()
          pinToLatest(o)
        }
      } catch (error) { o.error = `Your message is still here. ${error.message}` }
      finally { o.sending = false; redraw() }
      return
    }
    agentDraftController.collapseAll()
    pinToLatest(o)
    o.sending = true; o.pending = { id: 'pending-send', author: owner().id, kind: 'message', text, attachments, reply_to, reply_source: reply_thread ? o.replyTo : null }; o.error = ''; st.mention = null; redraw()
    let accepted = false
    // Keep the draft until acceptance. A lost response never auto-resends a
    // message: Retry is an explicit act and the durable record is readable.
    try {
      const answer = await sendRequest(transport, 'POST', `${path(o.thread.id)}/messages`, { text, ...reference, ...(attachments.length ? { attachments: attachments.map((f) => f.path) } : {}) })
      accepted = true
      const message = readAcceptedMessage(answer)
      if (cleanTitle) {
        if (st.open === o) patch({ title: cleanTitle })
        else transport('PATCH', path(o.thread.id), { title: cleanTitle }).catch(() => {})
      }
      if (st.drafts.get(o.thread.id)?.text.trim() === text) st.drafts.delete(o.thread.id)
      if (st.open !== o) return
      o.replyTo = null; o.changingDraft = null; draft.value = ''; compose.clear()
      applyThreadEvent(o, { type: 'message.done', message, advanceCursor: false })
      receivedNote(o, message)
      watchSendEcho(o, message)
      refreshList()
    } catch (e) { o.error = accepted ? `Message sent. ${e.message} Refresh to read the latest reply.` : e.status
      ? `${e.message} Your message is still here.`
      : 'Couldn’t confirm the send. Your message is still here. Refresh the thread to check before sending again.' }
    finally { o.sending = false; o.pending = null; redraw() }
  }
  function mention() {
    if (!st.open) return
    if (draft.value.trim()) listeningPulse(st.open, Date.now(), globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches)
    const at = draft.selectionStart ?? draft.value.length
    const match = /(?:^|\s)@([^\s@]*)$/.exec(draft.value.slice(0, at))
    st.mention = match ? { query: match[1], at, start: at - match[1].length - 1 } : null
  }
  function mentionChoices() {
    return choicesForMention(catalog(), st.mention?.query ?? '')
  }
  function toggleMention() {
    const m = st.mention
    let at
    if (m) {
      draft.value = draft.value.slice(0, m.start) + draft.value.slice(m.at)
      at = m.start
      st.mention = null
    } else {
      at = draft.selectionStart ?? draft.value.length
      const tag = at > 0 && !/\s$/.test(draft.value.slice(0, at)) ? ' @' : '@'
      draft.value = draft.value.slice(0, at) + tag + draft.value.slice(at)
      at += tag.length
      st.mention = { query: '', at, start: at - 1 }
    }
    draft.focus(); draft.setSelectionRange(at)
    compose.changed(); saveCompose(); redraw()
  }
  function insertMention(a) {
    const m = st.mention
    if (!m) return
    const prefix = m.start > 0 && !/\s$/.test(draft.value.slice(0, m.start)) ? ' ' : ''
    const tag = `${prefix}@${a.id} `
    draft.value = draft.value.slice(0, m.start) + tag + draft.value.slice(m.at)
    // The shared field is kept across redraws. Restore its caret now: a
    // deferred rewrite can race the next keystrokes and discard/reorder them.
    draft.focus(); draft.setSelectionRange(m.start + tag.length)
    st.mention = null; compose.changed(); saveCompose(); redraw()
  }
  const answering = new Set()
  const cards = createPermissionCards({ schedule: redraw, answering, answerPermission: async (requestId, behavior, extra, { onCard = false } = {}) => {
    const o = st.open, p = o?.permissions.get(requestId)
    if (!o || !p || answering.has(requestId)) return false
    answering.add(requestId); o.error = ''; redraw()
    try {
      if (!p.session_id) throw new Error('The runtime did not identify the session for this request.')
      await transport('POST', `/sessions/${encodeURIComponent(p.session_id)}/permissions/${encodeURIComponent(requestId)}`, { behavior, ...extra })
      o.permissions.delete(requestId); forgetAnswers(o, requestId); return true
    } catch (e) {
      if (e.status === 404) { o.permissions.delete(requestId); forgetAnswers(o, requestId); return true }
      if (onCard && e.status === 400) return e.message
      o.error = e.message; return false
    } finally { answering.delete(requestId); redraw() }
  } })
  function forgetAnswers(o, requestId) { cards.questionDrafts.delete(requestId) }
  function permission(p, { trailing = false } = {}) {
    return h('div', { class: 'approve tt-approval', key: `permission:${p.request_id}`, ...(trailing ? { 'data-thread-trailing': 'true' } : {}) },
      h('div', { class: 'kicker', text: name(p.persona) }),
      p.kind === 'question' ? h('div', { class: 'question', role: 'form', 'aria-label': 'A question from the agent' }, ...cards.questionBody(p))
        : cards.askRow(p, { agentName: name(p.persona) }, ''))
  }
  async function markRead(o) {
    if (!visible()) { o.readOnShow = true; return }
    if (o.readFailed || o.loading || o.creating || o.createFailed) return
    if (o.marking) { o.markAgain = true; return }
    o.marking = true
    try {
      const answer = await transport('PATCH', path(o.thread.id), { seen: true })
      if (answer && typeof answer === 'object' && answer.id === o.thread.id) {
        updateRow(readThreadSummary(answer))
        redraw()
      }
      refreshList()
    } catch { /* Reading must never block the conversation; retry on reaching its end. */ }
    finally {
      o.marking = false
      if (o.markAgain) {
        o.markAgain = false
        if (st.open === o && o.atEnd !== false) markRead(o)
      }
    }
  }
  async function earlier({ context = false } = {}) {
    const o = st.open
    if (!o || (!o.has_more && !o.gapBefore) || o.moreBusy || o.refreshing || o.loading) return
    if (!context && o.atEnd !== false) { o.atEnd = false; o.readingPosition = readingAnchor(dom.querySelector('.tt-stream')) }
    o.moreBusy = true; o.error = ''; o.historyError = ''; redraw()
    try {
      const before = o.gapBefore ?? o.messages.find((m) => !m.streaming)?.id
      const body = await (o.quotes?.page(before) ?? transportHistory(o, before ?? ''))
      if (st.open !== o) return
      rememberReading(o)
      const existing = new Set(o.messages.map((m) => m.id))
      const extra = body.messages.filter((m) => !existing.has(m.id))
      const joined = mergeHistory(o.messages, body.messages, o.gapBefore)
      o.messages = joined.messages
      refreshCreationCards(extra)
      if (o.gapBefore) {
        o.gapBefore = body.has_more && !joined.connected && extra.length ? body.messages[0].id : null
        if (joined.extendsStart) o.has_more = body.has_more
      } else {
        o.has_more = body.has_more && extra.length > 0
      }
      updateOpening(o)
      if (!context) o.needsContext = false
    } catch (e) { o.historyError = e.message; o.needsContext = false; o.gapBefore = null; o.landing = false }
    finally { o.moreBusy = false; redraw() }
  }
  const pinRequests = new Set()
  const escapeAttr = (value) => typeof CSS !== 'undefined' && typeof CSS.escape === 'function'
    ? CSS.escape(String(value)) : String(value).replace(/["\\]/g, '\\$&')
  const isMenuShortcut = (event) => event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')
  const ownerActive = (owner) => owner === '@core' || registry.owners.includes(owner)
  const resolveGlyph = (glyph, size = 18) => !glyph ? null
    : typeof glyph === 'function' ? glyph(size)
    : typeof glyph === 'string' ? (icon[glyph]?.(size) ?? null)
    : glyph.nodeType ? glyph : null
  let press, ignoreRowClick, pluginSurfaceSerial = 0
  function endRowPress() { clearTimeout(press?.timer); press = null }
  function clearMenus({ keepSurface = false } = {}) {
    st.rowMenu = null; st.groupMenu = null; st.listMenu = false; st.personaMenu = null
    if (st.open) st.open.headerMenu = false
    if (!keepSurface) st.pluginSurface = null
  }
  function closePluginSurface() {
    if (!st.pluginSurface) return
    st.pluginSurface = null; redraw()
  }
  function backPluginSurface() {
    const current = st.pluginSurface
    if (!current) return
    st.pluginSurface = current.stack.length > 1 ? { ...current, stack: current.stack.slice(0, -1) } : null
    redraw()
  }
  function openPluginSurface(owner, scope, defaultAnchor, spec, { push = false } = {}) {
    if (!spec || typeof spec.render !== 'function' || !ownerActive(owner)) return
    const frame = { id: spec.key ?? `surface:${++pluginSurfaceSerial}`, spec, anchor: spec.anchor ?? defaultAnchor ?? null }
    clearMenus({ keepSurface: true })
    const prev = push && st.pluginSurface?.owner === owner && st.pluginSurface?.scope === scope ? st.pluginSurface.stack : []
    st.pluginSurface = { owner, scope, stack: [...prev, frame] }
    redraw()
  }
  function renderPluginSurface(scope) {
    const current = st.pluginSurface
    if (!current || current.scope !== scope || !current.stack.length) return null
    if (!ownerActive(current.owner)) { st.pluginSurface = null; return null }
    const { spec, anchor, id } = current.stack.at(-1)
    const body = registry.invoke({ owner: current.owner, render: spec.render }, 'render', {
      close: closePluginSurface, back: backPluginSurface,
      openSurface: (nextSpec) => openPluginSurface(current.owner, scope, anchor, nextSpec, { push: true }),
      anchor, wide: st.wide, panel: sidePanel ? 'side' : 'main',
    })
    if (!ownerActive(current.owner) || !body) { st.pluginSurface = null; return null }
    const node = body.nodeType === 1 ? body : h('div', { class: 'popover tt-plugin-surface' }, body)
    if (node.__key == null) node.__key = `plugin-surface:${current.owner}:${id}`
    return menuSurface(node, {
      title: spec.title ?? '', heading: spec.heading ?? true, width: spec.width ?? 340,
      anchor, fallbackPlacement: spec.fallbackPlacement ?? 'center',
      initialFocus: spec.initialFocus ?? null, centered: Boolean(spec.centered),
      anchored: Boolean(spec.anchored), close: closePluginSurface, back: backPluginSurface,
    })
  }
  function animateMoved(selector, before, { focusSelector = null } = {}) {
    if (typeof requestAnimationFrame !== 'function') return false
    let animated = false
    requestAnimationFrame(() => {
      const el = dom.querySelector?.(selector)
      if (focusSelector) el?.querySelector?.(focusSelector)?.focus?.({ preventScroll: true })
      if (el && before && !globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
        const after = el.getBoundingClientRect?.()
        if (after && Math.abs(before.top - after.top) > 0.5) {
          animated = true
          const offset = Math.max(-32, Math.min(32, before.top - after.top))
          el.animate?.([{ transform: `translateY(${offset}px)`, opacity: .7 }, { transform: 'none', opacity: 1 }], { duration: 170, easing: 'ease-out' })
        }
      }
    })
    return () => animated
  }
  async function patchThread(t, body) {
    if (st.open?.thread.id === t.id) return await patch(body)
    try {
      const row = readThreadSummary(await transport('PATCH', path(t.id), body))
      if (row.id !== t.id) throw new Error('The runtime answered for a different thread.')
      listingRequest++; updateRow(row); redraw()
      return true
    } catch (error) { st.error = error.message; redraw(); return false }
  }
  function buildMenuRows(owner, rawItems, { scope, anchor, close, baseCtx, asDetails = false, beforeRun = null, detailsAnchorPrefix = null }) {
    const items = (Array.isArray(rawItems) ? rawItems : [rawItems]).flat().filter(Boolean)
    const out = []
    for (let i = 0; i < items.length; i++) {
      const item = items[i]
      if (item?.nodeType) { out.push(item); continue }
      if (!item || typeof item.label !== 'string' || !item.label) continue
      const key = `plugin:${owner}:${item.id ?? i}`
      const detailsAttr = asDetails && detailsAnchorPrefix ? `${detailsAnchorPrefix}:${owner}:${item.id ?? i}` : null
      const itemAnchor = detailsAttr ? `[data-thread-action="${escapeAttr(detailsAttr)}"]` : anchor
      const glyph = resolveGlyph(item.icon, 18)
      const lead = asDetails && glyph ? h('span', { class: 'icon-tile' }, glyph) : glyph
      const classes = ['setrow']
      if (item.danger) classes.push('tt-danger')
      if (item.chevron) classes.push('tt-menu-drill')
      if (item.className) classes.push(item.className)
      out.push(settingsRow({
        key, title: item.label, sub: item.sub ?? null, lead, right: item.right ?? null,
        onclick: () => {
          if (item.disabled || typeof item.run !== 'function') return
          const after = beforeRun?.()
          let opened = false
          const openSurface = (spec) => { opened = true; openPluginSurface(owner, scope, itemAnchor, spec) }
          const result = registry.invoke({ owner, run: item.run }, 'run', { ...baseCtx, anchor: itemAnchor, close, openSurface })
          if (!ownerActive(owner)) { st.pluginSurface = null; close(); return }
          if (!opened) close()
          const ran = after?.()
          if (result && typeof result.then === 'function') result.then(() => { if (!ran?.()) after?.() }, () => {})
        },
        props: {
          type: 'button', class: classes.join(' '), disabled: Boolean(item.disabled),
          ...(asDetails ? {} : { role: 'menuitem' }),
          ...(detailsAttr ? { 'data-thread-action': detailsAttr } : {}),
        },
      }))
    }
    return out
  }
  const groupSummary = (group) => group
    ? { id: group.id, owner: group.owner, title: group.title, pinned: group.pinned, expanded: group.expanded, threadIds: group.threads.map(x => x.id) }
    : null
  function threadMenuItems(t, source, { scope, anchor, close, group = null, asDetails = false, disabled = false }) {
    const baseCtx = {
      thread: t, source, panel: sidePanel ? 'side' : 'main', wide: st.wide,
      archived: Boolean(t.archived), anchor, group: groupSummary(group), close,
      patch: (body) => patchThread(t, body),
    }
    const entries = registry.entries('thread.menu.item', baseCtx).filter(entry => !entry.component)
    const rows = []
    for (const entry of entries) {
      if (!ownerActive(entry.owner)) continue
      const raw = registry.invoke(entry, 'render', { ...baseCtx, openSurface: (spec) => openPluginSurface(entry.owner, scope, anchor, spec) })
      if (!ownerActive(entry.owner) || !raw) continue
      const mapped = buildMenuRows(entry.owner, raw, {
        scope, anchor, close, baseCtx, asDetails,
        detailsAnchorPrefix: asDetails ? elementId(`details:${t.id}`) : null,
      })
      if (disabled) for (const node of mapped) if (node.nodeName?.toUpperCase() === 'BUTTON') node.setAttribute('disabled', '')
      rows.push(...mapped)
    }
    return rows
  }
  function resolveGroups(sourceThreads) {
    const live = sourceThreads.filter(t => !t.archived)
    const ctx = { threads: live, wide: st.wide, archived: Boolean(st.archived), query: st.query, state: st }
    const entries = registry.entries('thread.list.group', ctx).filter(entry => !entry.component)
    if (!entries.length) return { groups: [], byThreadId: new Map(), loose: sourceThreads }
    const byId = new Map(live.map(t => [t.id, t]))
    const claimed = new Set(), groups = [], byThreadId = new Map()
    let failed = false
    for (const entry of entries) {
      if (!ownerActive(entry.owner)) { failed = true; continue }
      const raw = registry.invoke(entry, 'render', ctx)
      if (!ownerActive(entry.owner)) { failed = true; continue }
      if (!Array.isArray(raw)) continue
      const seenIds = new Set()
      for (const spec of raw) {
        if (!spec || typeof spec.id !== 'string' || !spec.id || seenIds.has(spec.id) || !Array.isArray(spec.threadIds)) continue
        seenIds.add(spec.id)
        const kids = [], local = new Set()
        for (const tid of spec.threadIds) {
          if (typeof tid !== 'string' || claimed.has(tid) || local.has(tid)) continue
          const item = byId.get(tid)
          if (!item) continue
          local.add(tid); kids.push(item)
        }
        if (!kids.length) continue
        if (!spec.preserveOrder) kids.sort((a, b) => compareThreads(a, b, { pinned: false }))
        const key = `${entry.owner}:${spec.id}`
        const sortAt = typeof spec.sortAt === 'string' && spec.sortAt ? spec.sortAt : String(kids[0].last?.at ?? kids[0].created ?? '')
        const group = {
          owner: entry.owner, id: spec.id, key,
          title: typeof spec.title === 'string' && spec.title ? spec.title : spec.id,
          menuTitle: typeof spec.menuTitle === 'string' && spec.menuTitle ? spec.menuTitle : null,
          pinned: Boolean(spec.pinned), pinFirst: Boolean(spec.pinFirst),
          pinChildren: spec.pinChildren !== false, expanded: Boolean(spec.expanded),
          sortAt, threads: kids, spec,
        }
        for (const kid of kids) { claimed.add(kid.id); byThreadId.set(kid.id, group) }
        groups.push(group)
      }
    }
    if (failed) return resolveGroups(sourceThreads)
    return { groups, byThreadId, loose: sourceThreads.filter(t => !claimed.has(t.id)) }
  }
  function groupForThread(t) {
    if (!t || t.archived) return null
    const pool = st.threads.some(row => row.id === t.id) ? st.threads : [...st.threads, t]
    return resolveGroups(pool).byThreadId.get(t.id) ?? null
  }
  const canPinThread = (t, group = null) => threadCanUnpin(t) && (!group || group.pinChildren !== false)
  async function pinRow(t) {
    if (!threadCanUnpin(t) || pinRequests.has(t.id)) return
    const selector = `[data-thread-row="${escapeAttr(t.id)}"]`
    const before = dom.querySelector?.(selector)?.getBoundingClientRect?.()
    const restoreFocus = Boolean(dom.activeElement?.closest?.(selector))
    pinRequests.add(t.id); st.rowMenu = null; redraw()
    try {
      if (st.open?.thread.id === t.id) await patch({ pinned: !t.pinned })
      else {
        const row = readThreadSummary(await transport('PATCH', path(t.id), { pinned: !t.pinned }))
        if (row.id !== t.id || row.pinned === t.pinned) throw new Error('The pin could not be changed.')
        listingRequest++; updateRow(row)
      }
      animateMoved(selector, before, { focusSelector: restoreFocus ? '.tt-row' : null })
    } catch (error) { st.error = error.message }
    finally { pinRequests.delete(t.id); redraw() }
  }
  const seenRequests = new Set()
  let markingAllSeen = false
  async function markRowSeen(t) {
    if (!(Number(t?.unread) > 0) || seenRequests.has(t.id)) return
    seenRequests.add(t.id); st.rowMenu = null; redraw()
    try {
      const row = readThreadSummary(await transport('PATCH', path(t.id), { seen: true }))
      if (row.id !== t.id) throw new Error('The runtime answered for a different thread.')
      listingRequest++; updateRow(row)
      if (visits.has(t.id)) {
        const saved = visits.get(t.id)
        visits.set(t.id, { ...saved, thread: row, unread: 0, firstUnseen: null })
      }
      if (st.open?.thread.id === t.id) {
        st.open.openingUnread = 0
        st.open.firstUnseen = null
      }
    } catch (error) { st.error = error.message }
    finally { seenRequests.delete(t.id); redraw() }
  }
  async function markAllSeen() {
    if (markingAllSeen || !st.threads.some((t) => Number(t.unread) > 0)) return
    markingAllSeen = true; st.listMenu = false; redraw()
    try {
      await transport('POST', '/threads/seen', {})
      listingRequest++
      st.threads = st.threads.map((t) => Number(t.unread) > 0 ? { ...t, unread: 0 } : t)
      for (const [id, saved] of visits.entries()) {
        if (saved.unread || saved.firstUnseen || Number(saved.thread?.unread) > 0) {
          visits.set(id, { ...saved, thread: saved.thread ? { ...saved.thread, unread: 0 } : saved.thread, unread: 0, firstUnseen: null })
        }
      }
      if (st.open) {
        if (st.open.thread && Number(st.open.thread.unread) > 0) st.open.thread = { ...st.open.thread, unread: 0 }
        st.open.openingUnread = 0
        st.open.firstUnseen = null
      }
      refreshList()
    } catch (error) { st.error = error.message }
    finally { markingAllSeen = false; redraw() }
  }
  function threadRow(t, { unread = true, inGroup = null, nested = false } = {}) {
    if (!unread) t = { ...t, unread: 0 }
    const options = activityOptions(t), activity = threadActivity(t, options)
    const subtitle = threadSubtitle(t, name, options)
    const live = activity.asking.length ? null : activity.working.length ? 'working' : activity.waiting.length ? 'waiting' : null
    const quiet = subtitle === 'Quiet'
    const current = st.wide && st.open?.thread.id === t.id
    const selected = current || (!st.wide && st.returning === t.id)
    const canPin = canPinThread(t, inGroup)
    const canMarkSeen = unread && Number(t.unread) > 0
    const pinLabel = t.pinned ? 'Unpin thread' : 'Pin thread'
    const anchor = `[data-thread-row="${escapeAttr(t.id)}"] .tt-row`
    const closeRowMenu = () => { if (st.rowMenu === t.id) { st.rowMenu = null; redraw() } }
    const hasMenu = () => canMarkSeen || canPin || threadMenuItems(t, 'row', { scope: 'list', anchor, close: closeRowMenu, group: inGroup }).length > 0
    const mayHaveMenu = canMarkSeen || canPin || registry.entries('thread.menu.item', {
      thread: t, source: 'row', panel: sidePanel ? 'side' : 'main', wide: st.wide, archived: Boolean(t.archived), group: groupSummary(inGroup),
    }).some(entry => !entry.component)
    const actions = () => {
      if (!hasMenu()) return false
      endRowPress(); clearMenus(); st.rowMenu = t.id; redraw()
      return true
    }
    const row = h('button', { class: `srow tt-row${quiet ? ' tt-quiet' : ''}${selected ? ' on' : ''}`, 'data-activity': live, key: t.id, title: t.title || 'New thread', 'aria-current': current ? 'page' : null, 'aria-description': subtitle,
      oncontextmenu: e => { if (actions()) e.preventDefault() },
      onkeydown: e => { if (isMenuShortcut(e) && actions()) { e.preventDefault(); e.stopPropagation() } },
      onpointerdown: e => {
        endRowPress(); ignoreRowClick = null
        if (e.pointerType !== 'touch' || !mayHaveMenu) return
        press = { x: e.clientX, y: e.clientY, timer: setTimeout(() => { if (actions()) ignoreRowClick = t.id }, 500) }
      },
      onpointermove: e => { if (press && Math.hypot(e.clientX - press.x, e.clientY - press.y) > 8) endRowPress() },
      onpointerup: endRowPress, onpointercancel: endRowPress,
      onclick: event => {
        if (ignoreRowClick === t.id || st.rowMenu === t.id) { ignoreRowClick = null; return }
        if (event.altKey && side()?.available()) side().openSide({ kind: 'thread', id: t.id })
        else open(t.id)
      } },
      rowTop({ face: h('div', { class: 'avatar-wrap' }, threadFace(t, nested ? 40 : 52)), title: t.title || 'New thread', subtitle: quiet ? null : subtitle,
        meta: [h('span', { class: 'srow-time' },
          (t.last?.at ?? t.created) ? h('time', { datetime: t.last?.at ?? t.created, title: formatDateTime(t.last?.at ?? t.created), text: when(t.last?.at ?? t.created) }) : null),
          h('span', { class: 'tt-row-notification' }, unread && t.unread ? h('span', { class: 'tt-unread', role: 'img', 'aria-label': 'Unread' }) : null)] }),
      side()?.available() ? h('span', { class: 'row-side-action', role: 'button', tabindex: '0', title: 'Open to the side', 'aria-label': `Open ${t.title || 'thread'} to the side`,
        onclick: event => { event.stopPropagation(); side().openSide({ kind: 'thread', id: t.id }) },
        onkeydown: event => { if (['Enter', ' '].includes(event.key)) { event.preventDefault(); event.stopPropagation(); side().openSide({ kind: 'thread', id: t.id }) } },
      }, icon.panelRight(16)) : null,
      side()?.visible() && side().st.side?.kind === 'thread' && side().st.side.id === t.id ? h('span', { class: 'row-side-mark', title: 'Open in side panel', 'aria-label': 'Open in side panel' }, icon.panelRight(13)) : null,
      registry.draw('thread.list.decoration', { thread: t, open: () => open(t.id) }),
      t.default ? h('span', { class: 'sr-only', text: `Default: ${name(t.default)}` }) : null)
    if (!mayHaveMenu) return row
    let menu = null
    if (st.rowMenu === t.id) {
      const pluginRows = threadMenuItems(t, 'row', { scope: 'list', anchor, close: closeRowMenu, group: inGroup })
      const menuRows = [
        canMarkSeen ? settingsRow({ key: 'core:seen', title: 'Mark as seen', lead: icon.check(18), onclick: () => markRowSeen(t), props: { type: 'button', role: 'menuitem', disabled: seenRequests.has(t.id) } }) : null,
        canPin ? settingsRow({ key: 'core:pin', title: pinLabel, lead: icon.pin(18), onclick: () => pinRow(t), props: { type: 'button', role: 'menuitem', disabled: pinRequests.has(t.id) } }) : null,
        ...pluginRows,
      ].filter(Boolean)
      if (menuRows.length) {
        menu = menuSurface(h('div', { class: 'popover tt-row-menu', role: 'menu' }, ...menuRows),
          { title: t.title || 'New thread', anchor, fallbackPlacement: 'center', close: closeRowMenu })
      } else st.rowMenu = null
    }
    return h('div', { key: t.id, class: 'tt-row-wrap', 'data-thread-row': t.id, 'data-pin-row': canPin ? t.id : null }, row, menu)
  }
  function groupRow(group) {
    const { owner, key, expanded, threads: kids, spec } = group
    const groupSelector = `[data-group-row="${escapeAttr(key)}"]`
    const anchor = `${groupSelector} .tt-group-row`
    const kidsId = elementId(`tt-group-kids-${key.replace(/[^a-zA-Z0-9_-]/g, '-')}`)
    const closeGroupMenu = () => { if (st.groupMenu === key) { st.groupMenu = null; redraw() } }
    const canToggle = typeof spec.toggle === 'function'
    const runToggle = () => { if (canToggle) registry.invoke({ owner, toggle: spec.toggle }, 'toggle') }
    const hasMenu = typeof spec.menu === 'function'
    const openGroupMenu = () => {
      if (!hasMenu) return false
      endRowPress(); clearMenus(); st.groupMenu = key; redraw()
      return true
    }
    const hasCurrent = st.wide && kids.some(k => st.open?.thread.id === k.id)
    const hasReturning = !st.wide && kids.some(k => st.returning === k.id)
    const timeStamp = typeof spec.time === 'string' && spec.time ? spec.time : null
    const subtitle = spec.subtitle ?? null
    const quiet = subtitle === null || subtitle === ''
    const ariaDescription = typeof spec.ariaDescription === 'string' ? spec.ariaDescription
      : typeof subtitle === 'string' && subtitle ? subtitle : `${kids.length} ${kids.length === 1 ? 'thread' : 'threads'}`
    const titleNode = spec.titleView != null
      ? h('div', { class: 'srow-title' }, ...(Array.isArray(spec.titleView) ? spec.titleView : [spec.titleView]))
      : h('div', { class: 'srow-title', text: group.title })
    const subtitleNode = quiet ? null
      : h('div', { class: 'srow-line' }, subtitle?.nodeType ? h('span', { class: 'srow-name' }, subtitle) : h('span', { class: 'srow-name', text: String(subtitle) }))
    const customRow = typeof spec.renderRow === 'function'
      ? registry.invoke({ owner, renderRow: spec.renderRow }, 'renderRow', { group: groupSummary(group), threads: kids, expanded, openMenu: openGroupMenu, toggle: runToggle })
      : null
    if (!ownerActive(owner)) return kids.map(t => threadRow(t))
    const pressKey = `group:${key}`
    const row = customRow?.nodeType === 1 ? customRow : h('button', {
      type: 'button',
      class: `srow tt-row tt-group-row${expanded ? ' open' : ''}${quiet ? ' tt-quiet' : ''}${!expanded && hasReturning ? ' on' : ''}${!expanded && hasCurrent ? ' tt-group-has-current' : ''}${typeof spec.className === 'string' && spec.className ? ` ${spec.className}` : ''}`,
      title: group.title,
      'aria-expanded': String(expanded),
      'aria-controls': kidsId,
      'aria-description': ariaDescription,
      oncontextmenu: e => { if (openGroupMenu()) e.preventDefault() },
      onkeydown: e => {
        if (isMenuShortcut(e) && openGroupMenu()) { e.preventDefault(); e.stopPropagation(); return }
        if (!e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey && canToggle) {
          if (e.key === 'ArrowRight' && !expanded) { e.preventDefault(); runToggle() }
          else if (e.key === 'ArrowLeft' && expanded) { e.preventDefault(); runToggle() }
        }
      },
      onpointerdown: e => {
        endRowPress(); ignoreRowClick = null
        if (e.pointerType !== 'touch' || !hasMenu) return
        press = { x: e.clientX, y: e.clientY, timer: setTimeout(() => { if (openGroupMenu()) ignoreRowClick = pressKey }, 500) }
      },
      onpointermove: e => { if (press && Math.hypot(e.clientX - press.x, e.clientY - press.y) > 8) endRowPress() },
      onpointerup: endRowPress, onpointercancel: endRowPress,
      onclick: () => {
        if (ignoreRowClick === pressKey || st.groupMenu === key) { ignoreRowClick = null; return }
        runToggle()
      },
    }, h('div', { class: 'srow-top' },
      h('div', { class: 'avatar-wrap' }, spec.face?.nodeType ? spec.face : h('span', { class: 'thread-tile tt-group-tile' }, icon.folder(22))),
      h('div', { class: 'srow-who' }, titleNode, subtitleNode),
      h('div', { class: 'srow-meta' },
        h('span', { class: 'srow-time' }, timeStamp ? h('time', { datetime: timeStamp, title: formatDateTime(timeStamp), text: when(timeStamp) }) : null),
        h('span', { class: 'tt-row-notification' }, spec.unread ? h('span', { class: 'tt-unread', role: 'img', 'aria-label': 'Unread' }) : null))))
    let menu = null
    if (st.groupMenu === key && hasMenu && ownerActive(owner)) {
      const baseCtx = { group: groupSummary(group), threads: kids, anchor, wide: st.wide, close: closeGroupMenu }
      const raw = registry.invoke({ owner, menu: spec.menu }, 'menu', {
        ...baseCtx, openSurface: (nextSpec) => openPluginSurface(owner, 'list', anchor, nextSpec),
      })
      if (ownerActive(owner) && raw) {
        const menuRows = buildMenuRows(owner, raw, {
          scope: 'list', anchor, close: closeGroupMenu, baseCtx,
          beforeRun: () => {
            const before = dom.querySelector?.(groupSelector)?.getBoundingClientRect?.()
            const restoreFocus = Boolean(dom.activeElement?.closest?.(groupSelector))
            return () => animateMoved(groupSelector, before, { focusSelector: restoreFocus ? '.tt-group-row' : null })
          },
        })
        if (menuRows.length) {
          menu = menuSurface(h('div', { class: 'popover tt-group-menu', role: 'menu' }, ...menuRows),
            { title: group.menuTitle ?? group.title, anchor, fallbackPlacement: 'center', close: closeGroupMenu })
        } else st.groupMenu = null
      } else st.groupMenu = null
    }
    return h('div', { key: `group:${key}`, class: `tt-group${expanded ? ' open' : ''}`, 'data-group-row': key },
      h('div', { class: 'tt-row-wrap tt-group-wrap' }, row, menu),
      h('div', { class: `tt-group-kids${expanded ? ' open' : ''}`, id: kidsId, key: `kids:${key}`, inert: !expanded ? true : null, 'aria-hidden': !expanded ? 'true' : null },
        h('div', { class: 'tt-group-kids-inner' }, ...kids.map(t => threadRow(t, { inGroup: group, nested: true })))))
  }
  function rememberReading(o) {
    if (o.atEnd !== false) return
    const pane = dom.querySelector?.('.tt-stream')
    if (!pane) return
    if (pane.closest && pane.closest('.tt-thread')?.__key !== `thread:${o.thread.id}`) return
    o.replyAnchor ??= readingAnchor(pane) ?? o.readingPosition
  }
  function activityRows(agent) {
    const rows = st.threads.filter((t) => !t.archived && (!agent || t.members.some((m) => m.persona === agent)))
    return { pinned: rows.filter((t) => t.pinned), recent: rows.filter((t) => !t.pinned) }
  }
  function personaMenu() {
    const agent = catalog().find((a) => a.id === st.personaMenu)
    if (!agent) return null
    const close = () => { st.personaMenu = null; redraw() }
    const rows = st.threads.map((t) => st.open?.thread.id === t.id ? st.open.thread : t)
      .sort((a, b) => String(b.last?.at ?? b.created ?? '').localeCompare(String(a.last?.at ?? a.created ?? '')))
    const working = rows.find((t) => threadActivity(t, activityOptions(t)).working.some((m) => m.persona === agent.id))
    const replied = rows.flatMap((t) => [t.members.find((m) => m.persona === agent.id)?.last_spoke_at,
      t.last?.author === agent.id ? t.last.at : null]).filter(Boolean).sort().at(-1)
    const description = [agent.description, agent.role].find((text) => typeof text === 'string' && text.trim())?.trim()
    const current = () => button([
      h('span', { class: 'tt-persona-working-mark', 'aria-hidden': 'true' }),
      h('span', { class: 'tt-persona-current-label', text: `Working in ${working.title || 'New thread'}` }),
    ], () => { close(); open(working.id) }, { class: 'quietlink tt-persona-current' })
    return menuSurface(h('section', { class: 'sheet tt-persona-card', key: `persona-menu:${agent.id}`, id: 'thread-persona-menu',
      role: 'dialog', 'aria-describedby': 'agent-card-description' },
      h('div', { class: 'sheet-who tt-persona-hero' }, avatar(agent.id, 56),
        h('div', { class: 'tt-persona-about' }, h('h2', { class: 'display', text: agent.name }),
          h('div', { id: 'agent-card-description', class: 'tt-persona-description' }, !description && working ? current()
            : h('p', { text: description || (replied ? `Last reply · ${when(replied)}` : 'Start a thread together') })))),
      h('div', { class: 'tt-persona-actions' },
        button([icon.pencil(16), 'New thread'], () => { close(); create(agent.id) }, { class: 'pillbtn primary' }),
        button('Profile', () => { close(); openProfile(agent.id) }, { class: 'pillbtn content-mark' })),
      description && working ? current() : null),
    { title: agent.name, heading: false, width: 340, anchor: `[data-agent-menu=${JSON.stringify(agent.id)}]`, close })
  }
  function list(...args) { return registry.component('core.thread-list', { args, state: st, defaultView: () => builtinList(...args) }) }
  const lineKey = 'loam.chats.lineHeight.'
  function readLineHeight(layout) {
    try {
      const height = Number(localStorage.getItem(lineKey + layout))
      if (Number.isFinite(height) && height > 0) return height
    } catch {}
    return 0
  }
  const lineHeights = { compact: readLineHeight('compact'), wide: readLineHeight('wide') }
  function rememberLineHeight(layout, height) {
    if (lineHeights[layout] === height) return
    lineHeights[layout] = height
    try {
      if (height) localStorage.setItem(lineKey + layout, String(height))
      else localStorage.removeItem(lineKey + layout)
    } catch {}
  }
  let observedLine, lineObserver
  function observeLine(slot) {
    if (observedLine === slot) return
    lineObserver?.disconnect()
    observedLine = slot
    if (!slot || !globalThis.ResizeObserver) return
    lineObserver ??= new ResizeObserver(([{ target }]) => {
      const layout = target.dataset.lineLayout
      if (!target.isConnected || !layout) return
      const height = layoutPixels(target.getBoundingClientRect().height)
      // Keep enough precision to recover the same edge after CSS zoom.
      if (height > 0) rememberLineHeight(layout, Math.ceil(height * 1000) / 1000)
    })
    lineObserver.observe(slot)
  }
  const headerActionsKey = 'loam.thread.headerActions.'
  const HEADER_ACTIONS_LIMIT = 200
  function readHeaderActionsWidths(layout) {
    const out = new Map()
    try {
      const raw = JSON.parse(localStorage.getItem(headerActionsKey + layout) || '{}')
      if (raw && typeof raw === 'object') {
        for (const [id, val] of Object.entries(raw)) {
          const width = Number(val)
          if (id && Number.isFinite(width) && width > 0) out.set(id, width)
        }
      }
    } catch {}
    return out
  }
  const headerActionsWidths = {
    compact: readHeaderActionsWidths('compact'),
    wide: readHeaderActionsWidths('wide'),
  }
  function rememberHeaderActionsWidth(layout, threadId, width) {
    if (!threadId) return
    const map = headerActionsWidths[layout]
    const clean = width > 0 ? Math.ceil(width * 1000) / 1000 : 0
    if (clean > 0) {
      if (map.get(threadId) === clean) return
      map.delete(threadId)
      map.set(threadId, clean)
      while (map.size > HEADER_ACTIONS_LIMIT) map.delete(map.keys().next().value)
    } else {
      if (!map.has(threadId)) return
      map.delete(threadId)
    }
    try {
      if (map.size) localStorage.setItem(headerActionsKey + layout, JSON.stringify(Object.fromEntries(map)))
      else localStorage.removeItem(headerActionsKey + layout)
    } catch {}
  }
  let observedHeaderActions, observedHeaderActionsKey, headerActionsObserver
  function observeHeaderActions(slot) {
    const key = slot ? `${slot.dataset.headerActionsLayout ?? ''}:${slot.dataset.headerActionsThread ?? ''}` : ''
    if (observedHeaderActions === slot && observedHeaderActionsKey === key) return
    headerActionsObserver?.disconnect()
    observedHeaderActions = slot
    observedHeaderActionsKey = key
    if (!slot || !globalThis.ResizeObserver) return
    headerActionsObserver ??= new ResizeObserver(([{ target }]) => {
      const layout = target.dataset.headerActionsLayout
      const threadId = target.dataset.headerActionsThread
      if (!target.isConnected || !layout || !threadId) return
      const width = layoutPixels(target.getBoundingClientRect().width)
      if (width > 0) rememberHeaderActionsWidth(layout, threadId, width)
    })
    headerActionsObserver.observe(slot)
  }
  function headerActionsSlot(o, controls) {
    const layout = st.wide ? 'wide' : 'compact'
    const threadId = o.thread.id
    const pending = headerActionPending()
    const reserved = headerActionsWidths[layout].get(threadId) ?? 0
    const items = pending ? [] : controls('header').filter(Boolean)
    if (!pending && !items.length) {
      rememberHeaderActionsWidth(layout, threadId, 0)
      return null
    }
    if (!items.length) {
      if (!reserved) return null
      return h('div', { class: 'tt-header-actions', key: 'header-actions', 'aria-hidden': 'true',
        'data-header-actions-pending': 'true', style: { width: `${reserved}px` } })
    }
    return h('div', { class: 'tt-header-actions', key: 'header-actions',
      'data-header-actions-layout': layout, 'data-header-actions-thread': threadId }, ...items)
  }

  function listLine() {
    const layout = st.wide ? 'wide' : 'compact'
    const pending = linePending()
    const line = pending ? null : registry.draw('thread.list.line')[0]
    if (!pending && !line) rememberLineHeight(layout, 0)
    // The rows can paint while the provider and its initial CSS settle. Only
    // an empty slot needs a fixed height. A live one can size to its contents.
    return h('div', { class: 'tt-chats-line', key: 'thread-list-line', 'data-line-layout': line ? layout : null,
      'aria-hidden': line ? null : 'true', style: line ? null : { height: `${lineHeights[layout]}px` } }, line)
  }
  function builtinList(wide = st.wide) {
    st.wide = wide

    const rows = [...st.threads].sort((a, b) => compareThreads(a, b, { pinned: !st.archived })).filter((t) => Boolean(t.archived) === Boolean(st.archived)).filter((t) => `${t.title} ${strip(t.last?.text ?? '')}`.toLowerCase().includes(st.query.toLowerCase()))
    if (archiveQuery !== st.query) { archiveQuery = st.query; archiveLimit = archivePage; st.resetListScroll = true }
    const visible = st.archived ? rows.slice(0, archiveLimit) : rows
    const searching = Boolean(st.query.trim())
    const grouped = !st.archived && !searching ? resolveGroups(visible) : null
    const searchGroups = !st.archived && searching ? resolveGroups(st.threads).byThreadId : null
    const compareListItems = (a, b, { pinned = false } = {}) => {
      if (pinned) {
        const byLead = Number(Boolean(b.pinFirst)) - Number(Boolean(a.pinFirst))
        if (byLead) return byLead
      }
      return String(b.sortAt ?? '').localeCompare(String(a.sortAt ?? ''))
    }
    let pinnedNodes = null, recentNodes = null
    if (grouped?.groups.length) {
      const items = [
        ...grouped.loose.map(t => ({ kind: 'thread', thread: t, pinned: Boolean(t.pinned), pinFirst: Boolean(t.pin_first), sortAt: String(t.last?.at ?? t.created ?? '') })),
        ...grouped.groups.map(g => ({ kind: 'group', group: g, pinned: g.pinned, pinFirst: g.pinFirst, sortAt: g.sortAt })),
      ]
      const pinnedItems = items.filter(i => i.pinned).sort((a, b) => compareListItems(a, b, { pinned: true }))
      const recentItems = items.filter(i => !i.pinned).sort((a, b) => compareListItems(a, b))
      const drawItem = i => i.kind === 'group' ? groupRow(i.group) : threadRow(i.thread)
      if (pinnedItems.length) pinnedNodes = [h('h2', { class: 'group-kicker kicker tt-section-heading', text: 'Pinned' }), h('div', { class: 'tt-section', key: 'pinned' }, ...pinnedItems.map(drawItem))]
      if (recentItems.length) recentNodes = [h('h2', { class: 'group-kicker kicker tt-section-heading', text: 'Recent' }), h('div', { class: 'tt-section', key: 'recent' }, ...recentItems.map(drawItem))]
    } else {
      const drawThread = (t) => threadRow(t, searchGroups ? { inGroup: searchGroups.get(t.id) ?? null } : undefined)
      if (!st.archived && visible.some((t) => t.pinned)) pinnedNodes = [h('h2', { class: 'group-kicker kicker tt-section-heading', text: 'Pinned' }), h('div', { class: 'tt-section', key: 'pinned' }, ...visible.filter((t) => t.pinned).map(drawThread))]
      if (visible.some((t) => st.archived || !t.pinned)) recentNodes = [h('h2', { class: 'group-kicker kicker tt-section-heading', text: st.archived ? 'Archived threads' : 'Recent' }), h('div', { class: 'tt-section', key: 'recent' }, ...visible.filter((t) => st.archived || !t.pinned).map(drawThread))]
    }
    return h('section', { class: `${st.wide ? 'listcol' : 'screen home'} tt-list${st.wide && collapsed() ? ' away' : ''}`, inert: st.wide && collapsed() ? true : null, 'aria-hidden': st.wide && collapsed() ? 'true' : null, 'aria-label': 'Threads' },
      listHeading({ wide: st.wide, title: st.archived ? 'Archived' : 'Chats',
        leading: st.archived ? historyButton('Back to Chats', 'list') ?? round('Back to Chats', icon.chevronLeft(18), () => { if (!archiveAddress(false)) showArchived(false) }) : null,
        props: { class: `${st.wide ? 'list-head' : 'home-head'}${st.archived ? ' tt-archived-head' : ''}` }, actions: [
        !st.archived ? round('New thread', icon.pencil(18), () => create(), { class: `iconbtn${listIsMain() && !st.open && !st.personaMenu ? ' secondary' : ''}`, disabled: st.creating }) : null,
        round('Search threads', icon.search(18), () => { st.searchOpen = !st.searchOpen; st.focusSearch = st.searchOpen; redraw() }, { 'aria-expanded': String(Boolean(st.searchOpen)) }),
        ...(!st.archived ? registry.draw('thread.list.action', { wide: st.wide, archived: false, state: st }) : []),
        !st.archived ? round('Thread list actions', icon.dots(18), () => { const next = !st.listMenu; clearMenus(); st.listMenu = next; redraw() }, { 'aria-haspopup': 'menu', 'aria-expanded': String(Boolean(st.listMenu)) }) : null,
        st.wide && !st.archived ? round('Hide sidebar for a focused view', icon.panelLeft(18), () => collapse(true)) : null] }),

      st.listMenu ? menuSurface(h('div', { class: 'tt-list-menu popover', key: 'thread-list-menu', role: 'menu' },
        settingsRow({ title: st.personasHidden ? 'Show agents' : 'Hide agents', lead: icon.users(18), onclick: () => { st.personasHidden = !st.personasHidden; st.listMenu = false; redraw() } }),
        settingsRow({ title: 'New thread', lead: icon.pencil(18), onclick: () => { st.listMenu = false; create() } }),
        settingsRow({ title: 'Mark all as seen', lead: icon.checkDouble(18), onclick: () => markAllSeen(), props: { type: 'button', disabled: markingAllSeen || !st.threads.some((t) => Number(t.unread) > 0) } }),
        settingsRow({ title: 'Archived threads', lead: icon.folder(18), right: h('span', { class: 'muted', text: String(st.threads.filter(t => t.archived).length) }), onclick: () => { if (!archiveAddress(true)) showArchived(true) } })), { title: 'Thread list actions', anchor: '[aria-label="Thread list actions"]', close: () => { st.listMenu = false; redraw() } }) : null,
      renderPluginSurface('list'),
      st.fixture ? h('div', { class: 'tt-fixture' }, 'Design preview · sample threads', button('Exit', exitPreview, { class: 'quietlink tt-preview-exit' })) : null,
      !st.wide ? registry.draw('app.overlay', { slot: 'player' }) : null,
      h('div', { class: 'scroll', key: 'thread-list-scroll' },
        st.archived ? null : updateBanner?.(),
        st.archived ? null : listLine(),
        !st.archived && !st.personasHidden ? personaGrid({ agents: catalog(), loading: fixtureAgents === null && runtimeAgents === null && !agentsReady(), wide: st.wide, look, disabled: st.creating,
          onclick: (a) => { const next = st.personaMenu === a.id ? null : a.id; clearMenus(); st.personaMenu = next; redraw() }, label: (a) => `${a.name} menu`,
          buttonProps: (a) => ({ type: 'button', 'data-agent-menu': a.id, 'aria-haspopup': 'dialog', 'aria-expanded': String(st.personaMenu === a.id), 'aria-controls': st.personaMenu === a.id ? 'thread-persona-menu' : null }),
          props: { class: 'strip tt-personas' } }) : null,
        !st.archived ? personaMenu() : null,

        st.searchOpen ? h('div', { class: 'search tt-search' }, icon.search(16), h('input', { type: 'search', placeholder: 'Find a thread', 'aria-label': 'Find a thread', value: st.query, oninput: (e) => { st.query = e.target.value; redraw() } }), round('Close search', icon.close(12), () => { st.searchOpen = false; st.query = ''; redraw() })) : null,
        st.error ? errorBanner({
          message: st.error,
          surface: st.archived ? 'archived-thread-list' : 'thread-list',
          page: st.archived ? 'Archived threads' : 'Chats',
          inThread: false,
        }) : null,
        h('div', { class: 'tt-rows', key: 'thread-rows' }, selection.view(), pinnedNodes, recentNodes),
        // With no threads at all, the wide layout's pane already says so; the
        // list column does not say it twice.
        !rows.length && !(st.wide && !st.query && !st.archived && !st.loading) ? (st.loading ? emptyConversation({ title: 'Opening chats…', body: null })
          : emptyState({ object: st.query ? 'search' : st.archived ? 'archive' : 'speech', title: st.query ? 'No threads match' : st.archived ? 'No archived threads' : 'Room for a new thought', body: st.query ? 'Try another word.' : st.archived ? 'Threads you archive will appear here.' : 'Pick an agent above or start a thread.' })) : null,
        st.archived && visible.length < rows.length ? button('Load more archived threads', moreArchived, { class: 'quietlink tt-archive-more' }) : null))
  }
  function waitingLine(id, props = {}) {
    const now = Date.now()
    if (!awaitingSince.has(id)) awaitingSince.set(id, now)
    const wait = threadWaiting(st.open, id, name(id), now - awaitingSince.get(id))
    if (!wait) { awaitingSince.delete(id); return null }
    if (wait.nextMs !== null && now + wait.nextMs < awaitDue) {
      clearTimeout(awaitTimer); awaitDue = now + wait.nextMs
      awaitTimer = setTimeout(() => { awaitTimer = null; redraw() }, Math.max(16, wait.nextMs))
    }
    return thinkingLine({ key: `awaiting:${id}`, ...wait, props })
  }
  function clearTaskTimers(o) {
    if (!o) return
    for (const key of ['taskClock', 'taskFade', 'taskEmpty']) { clearTimeout(o[key]); o[key] = null }
  }
  function closeTasks() {
    const o = st.open
    if (!o) return
    o.tasksOpen = false; o.selectedTask = null; o.focusTasksReturn = true
    clearTimeout(o.taskClock); o.taskClock = null
    clearTimeout(o.taskEmpty); o.taskEmpty = null
    redraw()
  }
  function showTaskReply(id, kind = 'task') {
    const o = st.open
    closeTasks()
    o.focusTasksReturn = false
    clearTimeout(o.replyHighlightTimer)
    Object.assign(o, { replyJump: id, replyJumpFocus: true, jumpKind: kind, highlightedReply: null, savedAnchor: null, landAt: null,
      openingBoundary: null, replyAnchor: null, taskReplyAnchor: null, landing: false, atEnd: false, needsContext: false, historyError: '', error: '' })
    follow.release()
    redraw()
  }
  const replyAuthor = (message) => isOwner(message.author) ? 'You' : name(message.author)
  const replyTone = (message) => isOwner(message.author) ? 'var(--latte-espresso)' : look(message.author).color
  function replyFace(message) {
    return isOwner(message.author) ? h('span', { class: 'tt-you-face', 'aria-hidden': 'true', text: 'Y' }) : avatar(message.author, 22)
  }
  function startReply(message) {
    const o = st.open
    if (!o || o.sending || !canReply(message)) return
    rememberReading(o)
    o.replyTo = message; o.focusReplyDraft = true
    saveCompose(); redraw()
  }
  function cancelReply() {
    const o = st.open
    if (!o || o.sending || o.creating) return
    rememberReading(o)
    const source = o.replyTo?.thread
    o.replyTo = null; o.focusReplyDraft = true
    saveCompose(); redraw()
    if (source) patch({ draft_reply: null })
  }
  const quoteThread = (source) => st.threads.find((row) => row.id === source.thread)?.title ?? source.title
  function quoteHeading(message, { composing = false, source = null } = {}) {
    return h('strong', {}, composing ? `Replying to ${replyAuthor(message)}` : replyAuthor(message),
      source ? h('small', { class: 'tt-quote-thread', text: ` · ${quoteThread(source)}` }) : null)
  }
  function composingReply() {
    const o = st.open, m = o.replyTo
    return m ? h('div', { class: 'tt-reply-chip', key: 'reply-chip', role: 'group',
      'aria-label': `Replying to ${replyAuthor(m)}`, style: { '--quote-tone': replyTone(m) } },
      replyFace(m), h('div', { class: 'tt-quote-copy' }, quoteHeading(m, { composing: true, source: m.thread ? m : null }), h('span', { text: quoteLine(m) })),
      round(m.thread ? 'Remove quote' : 'Cancel reply', icon.close(12), cancelReply, { onpointerdown: (e) => e.preventDefault(), disabled: o.sending || o.creating })) : null
  }
  function messageQuote(message) {
    if (!message.reply_to) return null
    const o = st.open, source = message.reply_source
    const original = source ?? o.messages.find((m) => m.id === message.reply_to) ?? o.quotes?.get(message.reply_to)
    if (!canReply(original)) return h('div', { class: 'tt-quote tt-quote-missing', text: 'Earlier message' })
    const contents = [quoteHeading(original, { source }), h('span', { text: quoteLine(original) })]
    const props = { class: 'tt-quote', 'aria-label': `Jump to ${replyAuthor(original)}${source ? ` in ${quoteThread(source)}` : ''}: ${quoteLine(original)}`, style: { '--quote-tone': replyTone(original) } }
    return source
      ? h('a', { ...props, href: `${path(source.thread)}?message=${encodeURIComponent(original.id)}`, onclick: (e) => followThreadLink(e, { thread: source.thread, message: original.id }) }, contents)
      : button(contents, () => showTaskReply(original.id, 'quote'), props)
  }
  function branchLinks(message) {
    const links = st.open.branches.filter((row) => row.branched_from.message === message.id)
    return links.length ? h('div', { class: 'tt-branch-links' }, ...links.map((row) =>
      h('a', { key: row.id, class: 'tt-branch-link', href: path(row.id), onclick: (e) => followThreadLink(e, { thread: row.id }), text: `branched → ${row.title}` }))) : null
  }
  async function copyMessage(message) {
    const o = st.open
    // An agent's pictures are not words: Copy takes the words around them.
    const pictures = isOwner(message.author) ? null : replyImages(message)
    const copied = await copyText(messageSegments(message).filter((p) => p.text).map((p) => stripCardBlocks(stripVisualBlocks(pictures ? pictures.words(p.text) : p.text))).filter((t) => t?.trim()).join('\n\n') || quoteLine(message))
    if (!copied || st.open !== o) return
    clearTimeout(o.copyMessageTimer)
    o.copiedMessage = message.id; redraw()
    o.copyMessageTimer = setTimeout(() => {
      o.copiedMessage = null
      if (st.open === o) redraw()
    }, 1000)
  }
  function syncTasks(o) {
    const { count, tasks } = workFor(o)
    if (count || tasks.length) {
      o.taskCount = count
      o.taskVisible = true
      clearTimeout(o.taskFade); o.taskFade = null
      clearTimeout(o.taskEmpty); o.taskEmpty = null
    } else {
      if ((o.taskVisible || o.taskCount) && !o.taskFade) o.taskFade = setTimeout(() => {
        o.taskVisible = false; o.taskCount = 0; o.taskFade = null; if (st.open === o) redraw()
      }, 240)
      if (o.tasksOpen && !o.taskEmpty) o.taskEmpty = setTimeout(() => {
        o.taskEmpty = null; if (st.open === o) closeTasks()
      }, 1400)
    }
  }
  function taskIndicator() {
    const o = st.open, { count, tasks } = workFor(o), visible = count || tasks.length
    if (!o.taskVisible && !o.taskCount) return null
    const label = count ? `${count}${tasks.some((task) => task.kind === 'job') ? '' : ' background'} ${count === 1 ? 'task' : 'tasks'}` : 'Tasks · recently finished'
    return round(label, [icon.play(16), o.taskCount ? h('span', { class: 'tt-task-count', text: o.taskCount }) : null], (e) => {
      o.tasksOpen = true; o.selectedTask = null; o.focusTasks = true; o.headerMenu = false; redraw()
    }, { key: 'task-indicator', class: `iconbtn ghost tt-tasks-button${visible ? '' : ' leaving'}`, disabled: !visible,
      'aria-haspopup': 'dialog', 'aria-expanded': String(Boolean(o.tasksOpen)), 'aria-controls': elementId('thread-background-tasks') })
  }
  function taskPanel() {
    const o = st.open, { count, tasks } = workFor(o), visible = count || tasks.length
    const selected = tasks.find((task) => task.kind !== 'job' && task.id === o.selectedTask?.id && task.persona === o.selectedTask.persona)
    const back = selected ? () => { o.selectedTask = null; o.focusTaskRow = `${selected.persona}:${selected.id}`; redraw() } : closeTasks
    const date = (value) => taskElapsed(value) === null ? null : formatDateTime(value)
    if (visible && tasks.some((task) => task.kind === 'job' || date(task.started_at)) && !o.taskClock) {
      o.taskClock = setTimeout(() => { o.taskClock = null; if (st.open === o && o.tasksOpen) redraw() }, 60000)
    }
    return [h('button', { key: 'tasks-scrim', class: `tt-tasks-scrim ${st.wide ? 'popscrim' : 'scrim'}`, 'aria-label': 'Close tasks', tabindex: '-1', onclick: closeTasks }),
      menuSurface(h('section', { key: 'tasks-panel', id: elementId('thread-background-tasks'), class: `${st.wide ? 'popover' : 'sheet'} tt-tasks-panel`, role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Tasks',
        onkeydown: (e) => {
          if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeTasks() }
          if (e.key === 'Tab') {
            const controls = [...e.currentTarget.querySelectorAll('button:not(:disabled)')], at = controls.indexOf(document.activeElement)
            if (e.shiftKey && at <= 0) { e.preventDefault(); controls.at(-1)?.focus() }
            else if (!e.shiftKey && at === controls.length - 1) { e.preventDefault(); controls[0]?.focus() }
          }
        } }, !st.wide ? sheetHandle(closeTasks) : null,
        h('div', { class: 'tt-tasks-head' }, selected ? round('Back to task list', icon.chevronLeft(18), back) : null,
          h('h2', { class: 'display', tabindex: '-1', text: selected ? 'Task details' : 'Tasks' }),
          st.wide ? round('Close tasks', icon.close(14), closeTasks) : null),
        h('div', { class: 'tt-tasks-body' }, !visible ? h('p', { class: 'tt-tasks-empty', role: 'status', text: 'Nothing running' }) : selected ?
          h('div', { class: 'tt-task-details' }, h('div', { class: 'tt-task-who' }, avatar(selected.persona, 24), h('strong', { text: name(selected.persona) })),
            h('p', { class: 'tt-task-full', text: selected.description || 'Background work' }),
            h('p', { class: 'muted', text: date(selected.started_at) ? `Started ${date(selected.started_at)}` : 'Start time unavailable' }),
            selected.message ? button('Started in this reply', () => showTaskReply(selected.message), { class: 'quietlink tt-task-reply' }) : null) : [
          ...[...new Set(tasks.filter((task) => task.kind !== 'job').map((task) => task.persona))].map((persona) => h('section', { class: 'tt-task-group', key: persona, 'aria-label': name(persona) },
            h('h3', { class: 'tt-task-group-name' }, avatar(persona, 24), name(persona)),
            ...tasks.filter((task) => task.kind !== 'job' && task.persona === persona).map((task) => button([
              h('span', { class: 'tt-task-copy' }, h('span', { class: 'tt-task-title', text: taskTitle(task.description) })),
              taskElapsed(task.started_at) !== null ? h('time', { datetime: task.started_at, title: `Started ${date(task.started_at)}`, text: taskElapsed(task.started_at) }) : null,
            ], () => { o.selectedTask = { id: task.id, persona: task.persona }; o.focusTasks = true; redraw() }, { class: 'tt-task-row', key: `${task.persona}:${task.id}`, 'data-task': `${task.persona}:${task.id}` })))),
          ...tasks.filter((task) => task.kind === 'job').map(jobRow),
          count > tasks.filter((task) => task.state !== 'finished').length ? h('p', { class: 'tt-tasks-note', role: 'status', text: tasks.length ? 'Waiting for the remaining results…' : 'Waiting for results…' }) : null,
        ])), { title: 'Tasks', width: 420, heading: false, anchor: '.tt-tasks-button', close: closeTasks, back })]
  }
  function jobRow(job) {
    const elapsed = jobElapsed(job), link = job.state === 'finished' && job.receipt && openRef
    return h(link ? 'button' : 'div', { class: 'tt-task-row tt-job-row', key: `job:${job.job}`, 'data-job': job.job,
      ...(link ? { type: 'button', 'aria-label': `${job.title} · ${jobStatus(job)} · Open receipt`, onclick: () => { closeTasks(); openRef(job.receipt) } } : {}) },
      h('span', { class: 'tt-job-face', role: 'img', 'aria-label': name(job.persona) }, avatar(job.persona, 28)),
      h('span', { class: 'tt-task-copy' }, h('span', { class: 'tt-task-title', text: job.title }),
        h('span', { class: 'tt-task-name', text: job.scope ? `${job.project} ${job.scope}` : job.project }),
        h('span', { class: `tt-job-status${jobActivity(job)?.stuck ? ' tt-job-quiet' : ''}`, title: job.outcome_detail ?? (job.last_activity ? `Last engine event ${formatDateTime(job.last_activity)}` : undefined), text: jobStatus(job) })),
      elapsed !== null ? h('span', { class: 'tt-job-elapsed', 'aria-label': `Elapsed ${elapsed}`, text: elapsed }) : null,
      link ? icon.chevronRight(14) : null)
  }

  // Only the single-thread read carries jobs. Keep that reading independent
  // of list/member snapshots, which deliberately carry no job information.
  const workFor = (o) => threadBackground({ ...o.thread, ...o.jobReading })
  function readJobs(o, thread) {
    o.jobReading = { jobs: thread.jobs ?? [], jobs_error: thread.jobs_error ?? null }
    o.jobsReadAt = Date.now()
  }
  async function refreshJobs(o) {
    if (o.jobsReading || o.loading || o.refreshing || o.readFailed || o.creating || !transport) return
    o.jobsReading = true; o.jobsReadAt = Date.now()
    try {
      const body = await transport('GET', `${path(o.thread.id)}?limit=1&seen=0`)
      if (st.open !== o || body?.thread?.id !== o.thread.id) return
      readJobs(o, body.thread)
      redraw()
    } catch { /* Jobs are optional; a failed read must not disturb the thread. */ }
    finally { o.jobsReading = false }
  }
  function messageFooter(m, segments, mine) {
    if (m.queued) {
      const item = m.queued
      if (!item.error) {
        const active = item.leaseUntil > Date.now()
        const tried = item.attempts && (!active || item.attempts > 1)
        return h('div', { class: 'tt-send-status' },
          h('span', { role: 'status', text: 'Not sent yet' }),
          tried ? button('Retry', () => outbox.retry(item.order).catch(() => {
            if (st.open?.thread.id !== item.thread) return
            st.open.error = 'Couldn’t retry this message. It is still saved in this browser.'
            redraw()
          }), { class: 'quietlink', disabled: active }) : null)
      }
      return h('div', { class: 'tt-send-status' },
        h('span', { role: 'alert', 'data-error-handoff': 'own', text: `Not sent yet. ${item.error}` }),
        button('Edit message', async () => {
          if (draft.value.trim() || compose.files().length) return
          draft.value = item.body.text; compose.restore(item.attachments); st.open.replyTo = item.reply
          saveCompose()
          await outbox.remove(item.order)
          draft.focus(); redraw()
        }, { class: 'quietlink', disabled: Boolean(draft.value.trim() || compose.files().length) }),
        askAgentButton({
          message: `Not sent yet. ${item.error}`,
          surface: 'thread-send-refused',
          action: 'Sending a message in this thread',
          inThread: true,
          thread: st.open?.thread,
          panel: sidePanel ? 'side' : 'main',
          variant: 'inline',
          compact: true,
        }))
    }
    if (m.streaming || m.id === 'pending-send') return null
    const stamp = replyTimestamp(m.at)
    const turns = segments.filter((part) => part.item?.kind === 'result').map((part) => part.item)
    const facts = turns.map((item) => stepUI?.facts?.(item, m.engine) ?? []).filter((bits) => bits.length)
    if (!facts.length && !mine && m.kind !== 'system' && m.preset !== true) {
      const prov = providerCatalog().find((p) => p.id === m.engine)
      const provName = providerDisplayName(m.engine, providerCatalog())
      const named = /^<.*>$/.test(m.model ?? '') ? null : m.model
      const { modelName: modelFull, effort: eff } = named
        ? splitTurnModelAndEffort(prov, named, m.effort, (id) => modelLabel(prov, id).fullName)
        : { modelName: null, effort: m.effort || null }
      if (modelFull || eff) {
        const bits = []
        if (provName && (!modelFull || !modelFull.toLowerCase().startsWith(provName.toLowerCase()))) bits.push(provName)
        if (modelFull) bits.push(modelFull)
        if (eff) bits.push(`Thinking: ${eff}`)
        if (bits.length) facts.push(bits)
      }
    }
    const failed = turns.some((item) => item.isError)
    const opened = st.open.turnDetails?.has(m.id)
    const time = stamp ? h('time', { class: 'tt-message-time', datetime: stamp.dateTime, title: stamp.title, text: stamp.text }) : null
    const trailing = facts.length ? button(time ?? 'Details', () => {
      st.open.turnDetails ??= new Set()
      if (st.open.turnDetails.has(m.id)) st.open.turnDetails.delete(m.id)
      else {
        st.open.turnDetails.add(m.id)
        if (!m.streaming && !Array.isArray(m.steps)) st.open.replySteps?.ensure(m.id)
      }
      redraw()
    }, { class: `tt-time-button${failed ? ' err' : ''}`, title: stamp?.title ?? 'Recorded turn details', 'aria-label': `${failed ? 'Failed turn. ' : ''}${stamp ? `${stamp.title}. ` : ''}${opened ? 'Hide' : 'Show'} turn details`, 'aria-expanded': String(Boolean(opened)) }) : time
    const action = (label, glyph, onclick, props = {}) => {
      glyph.setAttribute('aria-hidden', 'true')
      return button(glyph, onclick, { class: `tt-footer-action tt-footer-${label.toLowerCase()}`, 'aria-label': label,
        title: (globalThis.matchMedia?.('(hover:hover)').matches ?? (globalThis.innerWidth ?? 0) >= 900) ? label : null, ...props })
    }
    const leading = canReply(m) ? h('span', { class: 'tt-footer-leading' },
      registry.draw('message.footer.action', { slot: 'reply', message: m, thread: st.open.thread, defaultView: () => action('Reply', icon.reply(15), () => startReply(m), { disabled: st.open.sending, onpointerdown: (e) => e.preventDefault() }) }),
      registry.draw('message.footer.action', { slot: 'branch', message: m, thread: st.open.thread, defaultView: () => action('Branch into a new thread', icon.branch(15), () => beginBranch(m), { class: 'tt-footer-action tt-footer-branch', 'aria-haspopup': 'dialog', 'aria-expanded': String(st.open.branch?.id === m.id) }) }),
      registry.draw('message.footer.action', { slot: 'copy', message: m, thread: st.open.thread, defaultView: () => action('Copy', st.open.copiedMessage === m.id ? icon.check(15) : icon.copy(15), () => copyMessage(m), { 'data-copied': st.open.copiedMessage === m.id ? '' : null }) }),
      registry.draw('message.footer.action', { slot: 'leading', message: m, thread: st.open.thread })) : null
    const rows = registry.reduce('message.footer.action', { slot: 'row', message: m, mine, leading, trailing, thread: st.open.thread, agent: catalog().find(a => a.id === m.author), agentName: name(m.author), defaultView: () => leading || trailing ? [h('div', { class: 'turnrow' }, leading, trailing)] : [] }, [])
    if (!rows.length) return null
    return h('div', { class: 'tt-reply-footer' }, rows,
      opened ? h('div', { class: 'tt-turn-facts', role: 'region', 'aria-label': 'Turn details' }, ...facts.map((bits) => h('div', { text: bits.join(' · ') }))) : null)
  }
  function creationCard(m) {
    const id = m.agent_created
    const roster = createAgents((fixtureAgents ?? agents()).filter(agent => !agent.archived))
    const current = roster.byId.get(id)
    return h('div', { class: 'card tt-agent-created', key: m.id, 'data-message-id': m.id },
      current ? blob(agentLook(id, roster), { size: 40, font: 18, decorative: true }) : null,
      h('div', { class: 'tt-agent-created-copy' },
        h('span', { class: 'tt-agent-created-label', text: 'Agent created' }),
        current || agentsReady() ? h('strong', { text: current?.name ?? 'No longer here' }) : null),
      current ? button('Start a chat', () => create(id), { class: 'pillbtn secondary', 'aria-label': `Start a chat with ${current.name}` }) : null)
  }
  function message(...args) { return registry.component('core.message', { args, message: args[0], thread: st.open?.thread, state: st, defaultView: () => builtinMessage(...args) }) }
  function builtinMessage(m) {
    const context = { message: m, thread: st.open.thread, state: st }
    const renderer = registry.entries('message.renderer', context).findLast(entry => !entry.component)
    if (renderer) return registry.invoke(renderer, 'render', context)
    if (m.agent_created) return creationCard(m)
    if (m.kind === 'system') {
      const names = m.joins?.names.map(name), joined = names?.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names.at(-1)}` : null
      const key = `system:${st.open.thread.id}:${m.id}`, shown = openMessages.has(key)
      const id = `system-${encodeURIComponent(st.open.thread.id)}-${encodeURIComponent(m.id)}`
      const words = (raw) => formatSystemLine(systemText(raw)).map(part => part.text).join('')
      const content = typeof m.link?.thread === 'string'
        ? h('a', { class: 'tt-branch-link', href: `${path(m.link.thread)}${m.link.message ? `#${encodeURIComponent(m.link.message)}` : ''}`, onclick: (e) => followThreadLink(e, m.link), text: words(m.text) })
        : joined ? `${name(m.joins.actor)} brought in ${joined}.` : words(m.text ?? `${m.actor ? name(m.actor) : 'You'} brought in ${name(m.member_joined)}`)
      return h('div', { class: `exitline tt-system${shown ? ' expanded' : ''}`, key: m.id, 'data-message-id': m.id, 'data-join-count': names?.length },
        h('div', { class: 'tt-system-text', id, 'data-system-key': key }, content),
        longSystemLines.has(key) ? button(shown ? 'Show less' : 'Show more', () => { if (shown) openMessages.delete(key); else openMessages.add(key); redraw() },
          { class: 'content-mark tt-system-toggle', 'aria-expanded': String(shown), 'aria-controls': id }) : null)
    }
    const mine = isOwner(m.author) || m === st.open.pending
    const permissions = [...st.open.permissions.values()].filter((p) => p.message_id === m.id)
    const anchoredCards = (st.open.pendingCards ?? []).filter((c) => c.status === 'pending' && c.message_id === m.id)
    const viewKey = `${st.open.thread.id}:${m.viewKey ?? m.id}`
    const handleCardChange = ({ cardId, state, response }) => {
      const openNow = st.open
      if (!openNow) return
      if (response?.card_states && typeof response.card_states === 'object') {
        openNow.cardStates = { ...response.card_states }
      } else if (cardId && state) {
        openNow.cardStates = { ...(openNow.cardStates ?? {}), [cardId]: state }
      }
      if (response?.card?.id) {
        applyThreadEvent(openNow, { type: 'card.updated', card: response.card })
      }
      if (response?.message?.id && !openNow.messages.some((row) => row.id === response.message.id)) {
        applyThreadEvent(openNow, { type: 'message.done', message: response.message })
      }
      registry.emit('card.updated', { type: 'card.updated', thread: openNow.thread.id, card_id: cardId, card: response?.card })
      redraw()
    }
    const movedOn = !mine && !m.streaming && hasAgentMovedOn(st.open.messages, m.id, m.author)
    // An agent's images, inline visuals, and interactive cards sit where it wrote them; what has no
    // place in its words, and everything the owner attached, is drawn as files.
    const pictures = mine ? null : replyImages(m, viewKey, { streaming: Boolean(m.streaming) })
    const visuals = mine ? null : replyVisuals(m, viewKey, { streaming: Boolean(m.streaming), api: st.fixture ? null : transport, openRef })
    const cards = mine ? null : replyCards(m, viewKey, {
      threadId: st.open.thread.id,
      streaming: Boolean(m.streaming),
      movedOn,
      states: st.open.cardStates ?? null,
      api: st.fixture ? null : transport,
      onStateChange: handleCardChange,
      onOpenGithub: openSettings ? () => openSettings('integration', 'github') : null,
    })
    const segments = messageSegments(m), lastText = segments.findLastIndex((part) => part.text?.trim())
    const cardOffsets = new Map()
    let seenCards = 0
    segments.forEach((part, idx) => {
      if (part.text !== undefined) {
        cardOffsets.set(idx, seenCards)
        seenCards += countClosedCards(part.text)
      }
    })
    const files = messageFiles(pictures ? pictures.rest(segments.filter((part) => part.text).map((part) => part.text)) : m.attachments, viewKey)
    const footer = messageFooter(m, segments, mine)
    const key = `thread:${st.open.thread.id}:${m.id}`, long = longMessages.has(key), shown = openMessages.has(key)
    // Live prose is already formatted. Completion must not send it through
    // the plain-text opening placeholder and replace it a second time.
    const liveText = (text) => {
      let out = pictures ? pictures.live(text) : text
      if (visuals) out = visuals.live(out)
      if (cards) out = cards.live(out)
      return out
    }
    const prose = (text, slot, cardOffset = 0) => {
      const slotCards = cards ? cards.forOffset(cardOffset) : null
      const mediaContext = pictures || visuals || cards
        ? { pictures, visuals, cards: slotCards, signature: `${pictures?.signature ?? ''}|${visuals?.signature ?? ''}|${cards?.signature ?? ''}:${cardOffset}` }
        : null
      return st.open.prose && !m.streaming && !m.viewKey
        ? kept(st.open.prose.node(text, `${m.id}:${slot}`, mediaContext))
        : mentionMarkdown(liveText(text), pictures, visuals, slotCards)
    }
    // Render the listing card separately so installation changes can update it while the reply stays cached.
    const said = (text, slot) => {
      const baseOffset = cardOffsets.get(slot) ?? 0
      const pieces = splitCards(text)
      if (pieces.length === 1 && pieces[0].text !== undefined) return prose(text, slot, baseOffset)
      const from = st.open.thread.title || 'the thread'
      let runningOffset = baseOffset
      return pieces.map((piece, j) => {
        if (piece.cards) {
          return marketCards?.(piece.cards, { from, key: `${m.id}:${slot}:${j}` }) ?? h('p', { class: 'market-card-plain', key: `cards:${m.id}:${slot}:${j}`, text: piece.cards.map(plainWords).join(', ') })
        }
        const off = runningOffset
        runningOffset += countClosedCards(piece.text)
        return prose(piece.text, `${slot}:${j}`, off)
      })
    }
    const handoff = mine && m.error_handoff && typeof m.error_handoff === 'object' ? m.error_handoff : null
    const handoffKey = handoff ? `handoff:${st.open.thread.id}:${m.id}` : ''
    const handoffRows = handoff ? formatErrorHandoffRows(handoff, (iso) => formatDateTime(iso) || iso) : []
    const handoffTitle = handoff
      ? (handoff.agent ? `You asked ${name(handoff.agent)} about an error` : (m.text || 'You asked your agent about an error'))
      : ''
    const isReceipt = mine && !handoff && Boolean(m.card_receipt) && !files
    const body = handoff
      ? h('div', { class: 'line right' }, h('div', { class: 'mine tt-handoff-wrap' },
          h('div', { class: 'tt-error-handoff', 'data-error-handoff-card': '' },
            h('span', { class: 'tt-handoff-label', text: handoffTitle }),
            handoffRows.length ? h('details', {
              class: 'tt-handoff-details',
              open: openMessages.has(handoffKey),
              ontoggle: (event) => {
                if (!event.currentTarget.isConnected) return
                if (event.currentTarget.open) openMessages.add(handoffKey)
                else openMessages.delete(handoffKey)
              },
            },
              h('summary', { class: 'tt-handoff-summary', text: 'Details' }),
              h('dl', { class: 'tt-handoff-facts' }, ...handoffRows.flatMap((row) => [
                h('dt', { text: row.label }),
                h('dd', { class: row.mono ? 'mono' : null, text: row.value }),
              ]))) : null),
          footer))
      : mine ? h('div', { class: 'line right' }, h('div', { class: 'mine' }, userBubble({ class: `${(m.queued || m.id === 'pending-send') ? 'pending ' : ''}tt-bubble${isReceipt ? ' tt-bubble-receipt' : ''}${files ? ' with-files' : ''}${long ? ' foldable' : ''}${long && !shown ? ' clamped' : ''}`, 'data-mine': key }, files, isReceipt ? null : messageQuote(m), isReceipt
      ? h('div', { class: 'user-message-body tt-receipt-body' }, h('span', { class: 'tt-receipt-tick', 'aria-hidden': 'true', text: '✓' }), h('span', { class: 'tt-receipt-text', text: receiptLabel(m.text) }))
      : h('div', { class: 'user-message-body' }, prose(m.text, 'person')),
      long && !isReceipt ? button(shown ? 'Show less' : 'Show more', () => { if (shown) openMessages.delete(key); else openMessages.add(key); redraw() }, { class: 'morebtn', 'aria-expanded': String(shown) }) : null), footer))
      : segments.map((part, index) => {
        if (part.text !== undefined) {
          const hasStepsAfter = segments.slice(index + 1).some((p) => !p.concurrent && (p.did?.length || p.steps?.length))
          const isInterim = Boolean(hasStepsAfter && part.text.trim())
          return h('div', { class: 'line left', key: `text:${index}` }, agentProse([
            said(part.text, index),
            // The files with no place in its words sit under its last words,
            // above the time and the actions, as the owner's sit in the bubble.
            index === lastText ? files : null,
            index === lastText ? footer : null,
          ], { class: `say agent md${m.streaming ? ' streaming' : ''}${isInterim ? ' tt-interim' : ''}` }))
        }
        if (part.steps) {
          const node = stepUI?.fold(part.steps, { agentName: name(m.author) })
          if (node) node.__key = `steps:${index}`
          return node
        }
        if (part.plan) return stepUI?.tool(part.plan)
        if (part.item) return part.item.kind === 'result' ? null : stepUI?.item(part.item)
        const id = `${m.viewKey ?? m.id}:${index}`, isOpen = st.open.didOpen?.has(id)
        const step = m.streaming && (!m.text || part.concurrent) && index === segments.length - 1 ? st.open.steps?.get(m.author) : null
        const live = step && !step.waiting && st.open.thread.members.find((member) => member.persona === m.author)?.working !== false
        const toolCount = part.did.filter((s) => saidStepText(s) === null).length || part.did.length
        return stepFold({ key: `steps:${index}`, open: Boolean(isOpen), facts: { count: toolCount, running: Boolean(live), failed: 0 }, live: live ? step.label : null, props: { class: 'line left' },
          toggle: () => { st.open.didOpen ??= new Set(); if (st.open.didOpen.has(id)) st.open.didOpen.delete(id); else { st.open.didOpen.add(id); if (!m.streaming) st.open.replySteps?.ensure(m.id) }; redraw() },
          body: part.did.map((s) => {
            const spoken = saidStepText(s)
            if (spoken !== null) return h('div', { class: 'tt-step-said md' }, ...mentionMarkdown(spoken))
            return h('div', { class: 'thinking', text: systemText(s.label).replace(/\s*·\s*$/, '') })
          }) })
      })
    const full = !m.preset && !mine && !m.streaming && !Array.isArray(m.steps), load = st.open.replySteps?.entries.get(m.id)
    const generating = m.streaming && memberGenerating(st.open, m.author)
    const hasSteps = !mine && segments.some((part) => part.did?.length || part.steps?.length)
    return h('article', { class: `tt-message${mine ? ' mine' : ''}${st.open.highlightedReply === m.id ? ' tt-reply-highlight' : ''}${canReply(m) ? ' tt-replyable' : ''}`, tabindex: '-1', key: m.viewKey ?? m.id, 'data-message-id': m.id, 'data-full-steps': full ? '' : null, 'data-live-member': generating ? m.author : null,
      onpointerdown: (e) => gesture.down(e, m), onpointermove: (e) => gesture.move(e), onpointerup: () => gesture.up(), onpointercancel: () => gesture.reset(), onclick: (e) => gesture.click(e) },
      canReply(m) ? h('span', { class: 'tt-swipe-reply', 'aria-hidden': 'true', text: '↩' }) : null,
      !mine ? messageQuote(m) : null,
      generating && !replyHasContent(m) && !hasSteps ? waitingLine(m.author) : body,
      generating && (replyHasContent(m)
        ? (!m.text || st.open.waiting?.has(m.author) || st.open.steps?.get(m.author)?.waiting)
        : (hasSteps && (st.open.waiting?.has(m.author) || st.open.steps?.get(m.author)?.waiting || !st.open.steps?.get(m.author)))) ? waitingLine(m.author) : null,
      !mine && lastText < 0 ? files : null, !mine && lastText < 0 ? footer : null,
      load?.status === 'error' ? h('div', { class: 'tt-steps-retry muted', role: 'status' }, 'Steps couldn’t be loaded. ', button('Try again', () => st.open.replySteps.ensure(m.id, true), { class: 'quietlink' }), ' ', askAgentButton({
        message: 'Steps couldn’t be loaded.',
        surface: 'thread-steps',
        action: 'Loading reply steps',
        inThread: true,
        thread: st.open?.thread,
        panel: sidePanel ? 'side' : 'main',
        variant: 'inline',
        compact: true,
      })) : null,
      ...anchoredCards.map((c) => h('div', { class: 'line left tt-pending-card-line', key: `pc:${c.id}` }, renderCard(c, { scope: `thread:${st.open.thread.id}`, api: st.fixture ? null : transport, onStateChange: handleCardChange }))),
      ...permissions.map(permission), branchLinks(m))
  }
  async function retryTurn(m) {
    const o = st.open
    if (!o || !m?.persona || o.retrying || o.sending) return
    o.retrying = m.persona; o.error = ''; redraw()
    try {
      const row = await transport('POST', `${path(o.thread.id)}/retry`, {
        persona: m.persona,
        ...(m.message_id ? { message: m.message_id } : {}),
      })
      if (row?.id) updateRow(readThreadSummary(row))
    } catch (e) { o.error = e.message }
    finally {
      if (o.retrying === m.persona) o.retrying = null
      redraw()
    }
  }
  async function dismissMark(m) {
    const o = st.open
    if (!o || !m?.mark) return
    const key = m.persona ?? ''
    if (o.dismissingMarks?.has(key)) return
    o.dismissingMarks ??= new Set()
    o.dismissingMarks.add(key)
    o.error = ''
    redraw()
    try {
      const res = await transport('POST', `${path(o.thread.id)}/dismiss-mark`, {
        persona: m.persona ?? null,
      })
      if (st.open === o) {
        if (Array.isArray(res?.marks)) o.marks = res.marks
        else o.marks = (o.marks ?? []).filter((mark) => (mark.persona ?? null) !== (m.persona ?? null))
      }
    } catch (e) {
      if (st.open === o) o.error = e.message
    } finally {
      o.dismissingMarks?.delete(key)
      if (st.open === o) redraw()
    }
  }
  // A turn that failed with the provider's error is a system line, not the
  // agent speaking it: what happened, where to fix it, the raw words behind
  // Details (failedTurnInfo).
  function failedTurnLine(m, info) {
    const o = st.open
    const canDismiss = Boolean(m.mark)
    const dismissing = Boolean(canDismiss && o?.dismissingMarks?.has(m.persona ?? ''))
    const busy = Boolean(o?.retrying || o?.sending || dismissing)
    const ask = info.kind !== 'setup' ? askAgentButton({
      message: [info.summary, info.note].filter(Boolean).join(' '),
      detail: info.raw || undefined,
      surface: `thread-turn-${info.kind}`,
      inThread: true,
      thread: o?.thread,
      panel: sidePanel ? 'side' : 'main',
      avoidEngine: ['limit', 'signin'].includes(info.kind) ? info.engine : null,
      variant: 'pill',
      className: 'tt-failed-ask',
    }) : null
    const dismissLabel = info.agent ? `Dismiss ${info.agent}’s error notice` : 'Dismiss notice'
    return h('div', { class: `exitline tt-system tt-system-failed${canDismiss ? ' has-dismiss' : ''}`, key: m.id, 'data-message-id': m.id, 'data-failure': info.kind },
      canDismiss ? h('button', {
        type: 'button',
        class: 'tt-failed-dismiss',
        'aria-label': dismissLabel,
        title: 'Dismiss',
        disabled: dismissing || o?.retrying === m.persona,
        onclick: () => dismissMark(m),
      }, h('span', { 'aria-hidden': 'true', text: '×' })) : null,
      h('p', { class: 'tt-failed-summary', text: info.summary }),
      info.note ? h('p', { class: 'tt-failed-note', text: info.note }) : null,
      h('div', { class: 'tt-failed-actions' },
        info.canSwitchModel ? button('Choose another model', () => openConfiguration(), { class: 'pillbtn tt-failed-model' }) : null,
        info.retryable ? button(o?.retrying === m.persona ? 'Trying again…' : 'Try again', () => retryTurn(m), { class: 'pillbtn tt-failed-retry', disabled: busy }) : null,
        info.action === 'providers' && openSettings ? button('Go to Connections', () => openSettings('providers'), { class: 'pillbtn tt-failed-go' }) : null,
        ask,
        info.kind !== 'setup' ? h('details', { class: 'tt-failed-details', open: openMessages.has(`failed:${st.open.thread.id}:${m.id}`), ontoggle: (event) => { if (event.currentTarget.isConnected) { if (event.currentTarget.open) openMessages.add(`failed:${st.open.thread.id}:${m.id}`); else openMessages.delete(`failed:${st.open.thread.id}:${m.id}`) } } },
          h('summary', { text: 'Details' }),
          h('pre', { class: 'tt-failed-raw', text: info.raw })) : null))
  }
  const engineOf = (display) => {
    const id = catalog().find((a) => a.name === display)?.id ?? String(display).toLowerCase()
    return st.open?.thread.members.find((member) => member.persona === id)?.engine ?? null
  }
  function receivedNote(o, message) {
    if (message?.unaddressed && !o.thread.default && o.note?.id !== message.id) {
      const note = o.note = { id: message.id, teach: false }
      firstThreadLesson().then(first => {
        if (first && o.note === note) { note.teach = true; redraw() }
      })
    }
    if (message?.first_tag) o.firstTag = message.id
  }
  function noteActions(m) {
    const o = st.open
    if (o.firstTag === m.id && m.first_tag && m.first_tag === o.thread.default) {
      return h('div', { class: 'tt-agent-note', role: 'status' },
        `${name(m.first_tag)} now answers this thread. `,
        button('Undo', () => patch({ default: null, if_default: m.first_tag }), { class: 'quietlink', disabled: o.patching }))
    }
    if (m.id !== o.note?.id || o.thread.default) return null
    async function choose(persona) {
      if (o.noteBusy) return
      o.noteBusy = true; o.error = ''; redraw()
      try {
        const row = await transport('POST', `${path(o.thread.id)}/answer`, { message: m.id, persona })
        updateRow(readThreadSummary(row)); o.note = null
      } catch (e) { o.error = e.message }
      finally { o.noteBusy = false; redraw() }
    }
    return h('div', { class: 'tt-agent-note', key: 'choose:' + m.id },
      o.note.teach ? h('p', { text: 'A thread can have an agent who answers by default. Tag anyone with @, or keep a thread for notes and conversations with several agents.' }) : null,
      o.note.teach || o.note.expanded ? [
        h('p', { text: 'Who should answer this message?' }),
        h('div', { class: 'profile-actions' }, ...catalog().map(a => button([avatar(a.id, 20), name(a.id)], () => choose(a.id), { disabled: o.noteBusy, 'aria-label': name(a.id) })),
          button('Keep as a note', () => { o.note = null; redraw() }, { class: 'quietlink' }))] :
        button('Ask an agent to answer', () => { o.note.expanded = true; redraw() }, { class: 'quietlink' }))
  }
  function messageRuns(messages, { beforeAll = [], afterById = new Map() } = {}) {
    const out = []
    let run = null
    if (beforeAll.length) out.push(...beforeAll.map((p) => permission(p)))
    for (const m of messages) {
      if (m.id === st.open.firstUnseen && st.open.openingUnread > 0) {
        run = null
        out.push(h('div', { class: 'tt-seen-strip tt-unread-strip', key: 'unread-boundary', 'data-unread-boundary': m.id },
          h('span', { class: 'tt-seen-count', text: `${st.open.openingUnread} new from the agents` })))
      }
      const failed = failedTurnInfo(m, { agentName: name, engineOf, providers: providerCatalog() })
      if (failed) {
        run = null
        out.push(failedTurnLine(m, failed))
      } else {
        const agent = m.kind !== 'system' && (st.open.thread.members.some((a) => a.persona === m.author) || catalog().some((a) => a.id === m.author))
        if (agent && !showReply(st.open, m)) continue
        if (!agent) {
          run = null
          out.push(message(m), noteActions(m))
        } else {
          const labels = replyChip(m, fixtureProviders ?? providers())
          const tooltip = [labels.provider, modelTooltip((fixtureProviders ?? providers()).find((p) => p.id === m.engine), m.model)].filter(Boolean).join(' · ')
          const identity = JSON.stringify([m.author, m.engine, m.model, m.kind === 'bulletin', m.viewKey])
          if (run?.identity !== identity) {
            const node = h('section', { class: 'tt-author-run', key: `author:${m.viewKey ?? m.id}`, 'data-author': m.author, 'aria-label': name(m.author), style: { '--tt-author-tone': look(m.author).color } },
              h('span', { class: 'tt-author-anchor', 'aria-hidden': 'true' }),
              h('div', { class: 'tt-speaker' }, h('div', { class: 'tt-author-pill' }, avatar(m.author, 24), h('span', { class: 'tt-author-name', text: name(m.author) }),
                labels.provider || labels.model ? h('span', { class: 'tt-author-meta', tabindex: '0', role: 'img', title: tooltip, 'aria-label': tooltip },
                  labels.provider ? h('span', { class: 'tt-author-provider' }, providerMark(m.engine, 12, providerGlyph(m.engine))) : null,
                  labels.model ? h('span', { class: 'tt-author-model', text: labels.model }) : null) : null,
                m.kind === 'bulletin' ? h('span', { class: 'tag', text: 'woke' }) : null)))
            run = { identity, node }; out.push(node)
          }
          run.node.appendChild(message(m))
        }
      }
      const anchored = afterById.get(m.id)
      if (anchored?.length) {
        run = null
        out.push(...anchored.map((p) => permission(p)))
      }
    }
    return out
  }
  function decorateMention(node, token) {
    const agent = catalog().find((a) => a.id.toLowerCase() === token.slice(1).toLowerCase())
    paintMention(node, agent ? look(agent.id) : null)
  }
  function clearListeningTimers(o) {
    for (const key of ['listenersTimer', 'listenerPress', 'listenerHintTimer', 'listenerSendTimer', 'listenerPulseTimer']) clearTimeout(o?.[key])
  }
  function pressListener(o, id, e) {
    if (e.pointerType !== 'touch') return
    clearTimeout(o.listenerPress); clearTimeout(o.listenerHintTimer)
    o.listenerPress = setTimeout(() => {
      if (st.open !== o || !o.listeners.has(id) || o.listeners.get(id).leaving) return
      o.listenerHint = id; redraw()
      o.listenerHintTimer = setTimeout(() => { o.listenerHint = null; if (st.open === o) redraw() }, 1800)
    }, 450)
  }
  function listeningFaces() {
    const o = st.open, now = Date.now(), reduced = globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    const sending = o.sending || now < (o.listenerSendingUntil ?? 0)
    const text = draft.value, dictating = compose.dictating?.()
    const resolved = listeningRecipients(o.thread, text, dictating, catalog())
    // Editing a mention can briefly resolve nobody, especially without a
    // default. Hold the last faces for this draft instead of treating that
    // redraw as its end. A new resolved set replaces them; clearing resets it.
    if (!text.trim() && !dictating) o.listeningIds = []
    else if (resolved.length) o.listeningIds = resolved
    const ids = sending ? [] : o.listeningIds ?? []
    if (compose.dictating?.() && !sending) listeningPulse(o, now, reduced, compose.audioLevel?.() ?? 0)
    const pulse = !reduced && now - (o.lastPulse ?? -Infinity) < 650 && !sending
    if (pulse) {
      clearTimeout(o.listenerPulseTimer)
      o.listenerPulseTimer = setTimeout(() => { if (st.open === o) redraw() }, 650 - (now - o.lastPulse))
    }
    const visible = ids.slice(0, 4), extra = ids.length - visible.length
    const wanted = [...visible, ...(extra ? ['more'] : [])]
    o.listeners ??= new Map()
    for (const [id, entry] of o.listeners) {
      if (wanted.includes(id)) { entry.leaving = false; entry.until = null }
      else if (!entry.leaving) { entry.leaving = true; entry.until = Date.now() + 240 }
      else if (Date.now() >= entry.until) o.listeners.delete(id)
    }
    for (const id of wanted) if (!o.listeners.has(id)) o.listeners.set(id, {})
    clearTimeout(o.listenersTimer); o.listenersTimer = null
    const leaving = [...o.listeners.values()].filter((entry) => entry.leaving)
    if (leaving.length) o.listenersTimer = setTimeout(() => { if (st.open === o) redraw() }, Math.max(1, Math.min(...leaving.map((entry) => entry.until)) - Date.now()))
    if (extra) o.listenerExtra = extra
    const remaining = ids.slice(4).map(name).join(', ')
    return h('div', { key: 'listeners', class: `tt-listeners${sending ? ' sending' : ''}`, role: 'group', 'aria-label': 'Message recipients' },
      ...[...o.listeners].map(([id, entry], i) => h('span', { key: id, class: `tt-listener${entry.leaving ? ' leaving' : ''}${o.listenerHint === id ? ' show-name' : ''}`, 'data-persona': id, role: 'img',
        title: id === 'more' ? remaining : name(id), 'aria-label': id === 'more' ? remaining : name(id), 'aria-hidden': entry.leaving ? 'true' : null,
        onpointerdown: (e) => pressListener(o, id, e), onpointerup: () => clearTimeout(o.listenerPress), onpointercancel: () => clearTimeout(o.listenerPress),
        onpointerleave: () => clearTimeout(o.listenerPress), oncontextmenu: (e) => e.preventDefault(),
        tabindex: entry.leaving ? '-1' : '0', style: { '--listener-tone': id === 'more' ? 'var(--paper-ink-3)' : look(id).color, '--listener-index': i, '--listener-shape': id === 'more' ? '8px' : look(id).shape, '--listener-strength': o.pulseStrength ?? 1 } },
        pulse && id !== 'more' && !entry.leaving ? h('span', { key: `pulse:${o.pulse}`, class: 'tt-listener-ripple', 'aria-hidden': 'true' }) : null,
        h('span', { class: 'tt-listener-look' }, id === 'more' ? h('span', { class: 'tt-listener-more', text: `+${extra || o.listenerExtra || 0}` }) : avatar(id, 26)))))
  }
  function mentionMarkdown(text, pictures = null, visuals = null, cards = null) {
    const nodes = renderText(text ?? '', { images: pictures?.images, visuals: visuals?.visuals, cards })
    const visit = (node) => {
      if (['CODE', 'PRE', 'A', 'FIGURE', 'IFRAME', 'DETAILS'].includes(node.nodeName) || node.classList?.contains?.('reply-visual') || node.classList?.contains?.('thread-card-wrap')) return
      for (const child of [...(node.childNodes ?? [])]) {
        if (child.nodeType !== 3) { visit(child); continue }
        const parts = String(child.nodeValue).split(/((?<![\w@])@[\p{L}\p{N}_-]+)/u)
        if (parts.length < 2) continue
        for (const part of parts) {
          const token = /^@[\p{L}\p{N}_-]+$/u.test(part) ? h('span', { class: 'mention', text: part }) : document.createTextNode(part)
          if (token.nodeType === 1) decorateMention(token, part)
          node.insertBefore(token, child)
        }
        node.removeChild(child)
      }
    }
    nodes.forEach(visit); return nodes
  }
  const providerCatalog = () => fixtureProviders ?? providers()
  const engineOverride = (member) => member && Object.hasOwn(member, 'engine_override') ? member.engine_override : member?.engine
  const providerName = (member) => providerDisplayName(member.engine, providerCatalog()) ?? 'Connect a provider'
  const modelName = (member) => modelLabel(providerCatalog().find((p) => p.id === member.engine), member.model).name ?? 'Agent’s default'
  const modelTitle = (member) => {
    const prov = providerCatalog().find((p) => p.id === member.engine)
    if (!member.model) return 'Agent’s default'
    if (prov?.id === 'antigravity' && isVariantModel(prov, member.model)) {
      const resolved = resolveVariantModel(prov, member.model, member.effort) || member.model
      return `${stripEffortTag(listedModelName(prov, resolved)) || modelLabel(prov, resolved).name || resolved} · ${resolved}`
    }
    return modelTooltip(prov, member.model) || 'Agent’s default'
  }
  const effectiveModel = (member) => {
    const prov = providerCatalog().find((p) => p.id === member.engine)
    return member.model ?? member.default_model ?? defaultsOf(prov).model ?? null
  }
  const memberEfforts = (member) => {
    const prov = providerCatalog().find((p) => p.id === member.engine)
    return effortsOf(prov, effectiveModel(member))
  }
  const memberDefaultEffort = (member) => {
    const prov = providerCatalog().find((p) => p.id === member.engine)
    const effModel = effectiveModel(member)
    const offered = memberEfforts(member)
    const fits = (lvl) => Boolean(lvl) && offered.some((e) => e.id === lvl)
    if (fits(member.default_effort)) return member.default_effort
    if (prov?.id === 'antigravity' && effModel) {
      const parsed = parseModelEffort(effModel, listedModelName(prov, effModel))
      if (parsed.encoded && parsed.level && (fits(parsed.level) || !offered.length)) return parsed.level
    }
    const provDef = defaultsOf(prov).effort
    return fits(provDef) ? provDef : null
  }
  const defaultEffortLabel = (member) => {
    const eff = memberDefaultEffort(member)
    return eff ? `Agent’s default · ${eff}` : 'Agent’s default'
  }
  const effortName = (member) => {
    const active = member.effort || memberDefaultEffort(member)
    return active ? `Thinking · ${active}` : 'Thinking'
  }
  const effortTitle = (member) => member.effort || defaultEffortLabel(member)
  const showThinking = (member) => {
    if (!member?.engine) return false
    if (!Object.hasOwn(member, 'effort') && !member.effort) return false
    return memberEfforts(member).length > 0 || Boolean(member.effort)
  }
  function openConfiguration() {
    const o = st.open
    o.configuration = { returnLabel: 'Providers & models' }
    o.choice = null
    o.focusConfiguration = true; st.mention = null; redraw()
  }
  function closeConfiguration() {
    const o = st.open
    if (!o) return
    o.configurationReturn = o.configuration?.returnLabel
    o.configuration = null; o.choice = null; redraw()
  }
  function configurationControl(member, field) {
    const o = st.open
    const kind = field === 'engine' ? 'Provider' : field === 'model' ? 'Model' : 'Thinking'
    const label = `${kind} for ${name(member.persona)}`
    const active = o.choice === `${field}:${member.persona}`
    const supported = field === 'engine' || Object.hasOwn(member, field)
    const pillLabel = field === 'engine' ? providerName(member) : field === 'model' ? modelName(member) : effortName(member)
    const pillTitle = field === 'model' ? `${label} · ${modelTitle(member)}` : field === 'effort' ? `${label} · ${effortTitle(member)}` : label
    return modelPill({ label: pillLabel, lead: field === 'engine' ? providerMark(member.engine, 14) : null,
      title: pillTitle, on: active, disabled: o.patching || !supported || (field !== 'engine' && !member.engine),
      onclick: () => {
        o.choice = active ? null : `${field}:${member.persona}`; redraw()
      }, props: { id: elementId(`tt-${field}-${member.persona}`), class: `modelbtn tt-${field}-select${active ? ' on' : ''}`, 'aria-label': label,
        'aria-description': pillLabel, 'data-value': member[field] ?? '',
        'aria-haspopup': 'listbox', 'aria-controls': elementId(`tt-${field}-${member.persona}-options`), 'aria-expanded': String(active),
        onkeydown: (e) => { if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); o.choice = `${field}:${member.persona}`; redraw() } } } })
  }
  function configurationOptions(member, field) {
    const o = st.open
    const kind = field === 'engine' ? 'Provider' : field === 'model' ? 'Model' : 'Thinking'
    const label = `${kind} for ${name(member.persona)}`
    if (o.choice !== `${field}:${member.persona}`) return null
    const catalog = providerCatalog()
    const prov = catalog.find((p) => p.id === member.engine)
    let options
    if (field === 'engine') {
      options = catalog.map((p) => {
        const note = PROVIDER_CHOICE_NOTE[p.id] ?? null
        const sub = [p.reason, note].filter(Boolean).join(' · ') || undefined
        return { ...p, name: p.name ?? p.id, reason: sub, disabled: p.connected !== true }
      })
      if (Object.hasOwn(member, 'engine_override')) options.unshift({ id: '', name: 'Agent’s default' })
      if (member.engine && !options.some((p) => p.id === member.engine)) options.push({ id: member.engine, name: member.engine, reason: 'Unavailable', disabled: true })
    } else if (field === 'model') {
      const listed = modelChoicesOf(prov)
      const multiSource = new Set(listed.map((m) => m.source).filter(Boolean)).size > 1
      options = [
        { id: '', name: 'Agent’s default' },
        ...listed.map((m) => ({
          ...m,
          reason: m.source && (multiSource || prov?.id === 'opencode') ? m.source : undefined,
        })),
      ]
      const savedBase = baseModelId(prov, member.model)
      if (savedBase && !options.some((m) => m.id === savedBase)) options.push({ id: savedBase, name: modelName(member), reason: 'Saved model' })
    } else {
      const listed = memberEfforts(member)
      options = [
        { id: '', name: defaultEffortLabel(member) },
        ...listed,
      ]
      if (member.effort && !options.some((e) => e.id === member.effort)) options.push({ id: member.effort, name: member.effort, reason: 'Saved level' })
    }
    const selected = field === 'engine' ? engineOverride(member) : field === 'model' ? baseModelId(prov, member.model) : member[field]
    const close = () => { o.choice = null; o.configurationFocus = label; redraw() }
    return menuSurface(h('div', { class: 'tt-configuration-options', id: elementId(`tt-${field}-${member.persona}-options`), role: 'listbox' }, ...options.map((option) => settingsRow({ title: option.name, sub: option.reason,
        lead: field === 'engine' ? providerMark(option.id, 18) : null,
        right: (option.id ?? '') === (selected ?? '') ? icon.check(16) : null,
        onclick: async () => {
          o.choice = null
          const value = option.id || null
          if (value !== selected) {
            o.configurationSaved = false
            let nextValue = value
            if (field === 'model' && value && prov?.id === 'antigravity' && isVariantModel(prov, value)) {
              const currentEff = member.effort
              const defLevel = memberDefaultEffort({ ...member, model: null })
              const targetLevel = (currentEff && effortFits(prov, value, currentEff))
                ? (defLevel ?? currentEff)
                : (currentEff ?? memberDefaultEffort(member) ?? null)
              nextValue = resolveVariantModel(prov, value, targetLevel)
            }
            const body = { [field]: { [member.persona]: nextValue } }
            if (field === 'model' && member.effort) {
              const nextModel = nextValue ?? member.default_model ?? defaultsOf(prov).model ?? null
              if (!effortFits(prov, nextModel, member.effort)) body.effort = { [member.persona]: null }
            }
            const ok = await patch(body)
            o.configurationSaved = ok
          }
          if (st.open === o) { o.configurationFocus = label; redraw() }
        }, props: { class: `setrow${(option.id ?? '') === (selected ?? '') ? ' on' : ''}`, role: 'option',
          'aria-selected': String((option.id ?? '') === (selected ?? '')), 'aria-disabled': String(Boolean(option.disabled)), tabindex: '-1', 'data-value': option.id ?? '', disabled: option.disabled,
          title: field === 'model' ? (option.isVariant ? option.name : modelTooltip(prov, option.id)) : option.name } }))),
      { title: label, close, heading: false, anchored: true, initialFocus: 'selected', width: 320,
        anchor: `[id=${JSON.stringify(elementId(`tt-${field}-${member.persona}`))}]` })
  }
  function configurationSheet() {
    const o = st.open
    if (!o?.configuration) return []
    const conf = o.configuration
    return [h('button', { key: 'configuration-scrim', class: 'scrim tt-configuration-scrim', 'aria-label': 'Close providers and models', tabindex: '-1', onclick: closeConfiguration }),
      menuSurface(h('section', { key: 'configuration', class: 'sheet tt-configuration', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Providers & models',
        onkeydown: (e) => {
          if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeConfiguration() }
          if (e.key === 'Tab') {
            const controls = [...e.currentTarget.querySelectorAll('button:not(:disabled)')], at = controls.indexOf(document.activeElement)
            if (e.shiftKey && at <= 0) { e.preventDefault(); controls.at(-1)?.focus() }
            else if (!e.shiftKey && at === controls.length - 1) { e.preventDefault(); controls[0]?.focus() }
          }
        } }, sheetHandle(closeConfiguration),
        h('div', { class: 'sheet-head' }, h('h2', { class: 'display sheet-title', tabindex: '-1', text: 'Providers & models' }),
          h('p', { class: 'tt-configuration-note', text: 'For this thread. Kept until you change them.' })),
        h('div', { class: 'tt-configuration-body' }, ...o.thread.members.map((member) => h('div', { class: 'tt-configuration-member', key: member.persona, 'data-member': member.persona },
          h('div', { class: 'tt-configuration-who' }, avatar(member.persona, 32), h('strong', { text: name(member.persona) }), member.persona === o.thread.default ? h('span', { class: 'tag', text: 'Default' }) : null),
          h('div', { class: 'tt-configuration-controls' }, configurationControl(member, 'engine'), configurationControl(member, 'model'), showThinking(member) ? configurationControl(member, 'effort') : null),
          configurationOptions(member, 'engine'), configurationOptions(member, 'model'), showThinking(member) ? configurationOptions(member, 'effort') : null,
          !Object.hasOwn(member, 'model') ? h('p', { class: 'tt-configuration-note', text: 'Model settings need a runtime update.' }) : null)),
          !o.thread.members.length ? h('p', { class: 'tt-configuration-note', text: 'Bring an agent into this thread to choose their provider and model.' }) : null,
          h('div', { class: 'tt-configuration-add' }, ...catalog().filter((a) => !o.thread.members.some((m) => m.persona === a.id)).map((a) => button([icon.plus(12), ` ${a.name}`], () => patch({ add: [a.id] }), { disabled: o.patching, 'aria-label': `Add ${a.name}` }))),
          o.error ? errorBanner({
            message: failureSentence(o.error),
            surface: 'thread-config',
            page: 'Thread › Providers & models',
            inThread: !o.creating && !o.createFailed && !o.readFailed && o.error !== 'This thread was deleted.',
            thread: o.thread,
            panel: sidePanel ? 'side' : 'main',
            onSent: () => { o.error = ''; o.deleteBlocked = null; if (st.open === o) closeConfiguration() },
          }) : null),
        h('div', { class: 'tt-configuration-foot' }, h('span', { role: 'status', text: o.patching ? 'Saving…' : o.configurationSaved ? 'Saved to this thread' : 'Each agent uses their own settings' }), button('Done', closeConfiguration))), { title: 'Providers & models', width: 480, heading: false, anchor: `button[aria-label=${JSON.stringify(conf.returnLabel)}]`, close: closeConfiguration }) ]
  }
  async function deleteThread() {
    const o = st.open
    if (!o || o.patching || o.creating || o.createFailed) return
    o.patching = true; o.error = ''; redraw()
    try { await transport('DELETE', path(o.thread.id)); listingRequest++; st.threads = st.threads.filter((t) => t.id !== o.thread.id); if (st.open === o) close() }
    catch (e) { o.error = e.status === 409 ? `Wait for ${[...o.typing][0] || o.thread.members.some((m) => m.busy || m.running) ? name([...o.typing][0] ?? o.thread.members.find((m) => m.busy || m.running).persona) : 'the current turn'} to finish, then delete.` : e.status === 405 ? 'Deleting threads needs a runtime update.' : failureSentence(e.message); o.deleteBlocked = e.status === 409 ? o.error : null }
    finally { o.patching = false; redraw() }
  }
  function hasExtensionView(view) {
    return registry.entries('thread.header.action', { slot: 'below', thread: st.open?.thread, state: st.open }).some(entry => entry.view === view)
  }
  function currentView() { return st.manage ? 'details' : st.open?.extensionView || null }
  function setView(view) {
    const o = st.open
    if (!o || (currentView() === (view || null))) return
    if (st.manage && o.atEnd === false) o.restoreTop = o.readingTop
    if (view === 'details') {
      const pane = dom.querySelector('.tt-stream')
      o.readingTop = pane?.scrollTop; o.readingPosition = readingAnchor(pane); o.focusDetails = true
    } else o.focusChat = true
    st.manage = view === 'details'
    o.extensionView = view && view !== 'details' ? view : null
    o.choice = null
    redraw()
  }
  function chooseView(view, options) {
    if (currentView() === view) return
    setView(view); viewAddress(view, options)
  }
  function showDetails() { chooseView('details') }
  function details() {
    const o = st.open, busy = o.patching || o.creating || o.createFailed
    const renameLocked = threadLocked(o.thread, 'rename'), iconLocked = threadLocked(o.thread, 'icon')
    const threadGroup = groupForThread(o.thread)
    const hideGroupedPin = Boolean(threadGroup && threadGroup.pinChildren === false)
    const canPin = threadCanUnpin(o.thread), archiveLocked = threadLocked(o.thread, 'archive'), deleteLocked = threadLocked(o.thread, 'delete')
    const detailItems = threadMenuItems(o.thread, 'details', { scope: 'details', anchor: null, close: closePluginSurface, group: threadGroup, asDetails: true, disabled: busy })
    const back = () => { chooseView(null); o.focusTitle = true }
    const history = historyButton()
    const lead = history ?? (st.wide ? null : button([icon.chevronLeft(18), 'Chat'], back, { class: 'backbtn' }))
    const actions = sidePanel ? [...side().controls().slice(0, 2), round('Thread actions', icon.dots(18), () => { back(); o.headerMenu = true; redraw() }), side().controls().at(-1)] : []
    if (st.wide && !history) actions.unshift(round('Close thread details', icon.close(16), back))
    return h('main', { class: 'tt-details', key: `details:${o.thread.id}` },
      panelHeader({ title: 'Thread details', back: lead, actions, props: { class: 'chat-head plain tt-details-head' } }),
      registry.draw('app.overlay', { slot: 'player' }),
      h('div', { class: 'tt-details-workspace' }, st.wide ? settingsNav({ title: null, active: o.detailsSection ?? 'identity',
        items: [{ id: 'identity', label: 'Conversation', glyph: icon.chat(18) }, { id: 'members', label: 'Members', glyph: icon.users(18) }, { id: 'manage', label: 'Manage', glyph: icon.sliders(18) }],
        choose: (item) => { o.detailsSection = item.id; const pane = dom.querySelector('.tt-details-scroll'), target = dom.querySelector(`#${elementId(`tt-${item.id}`)}`); if (pane && target) pane.scrollTo({ top: pane.scrollTop + layoutPixels(target.getBoundingClientRect().top - pane.getBoundingClientRect().top) - 24, behavior: globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' }); redraw() },
        props: { class: 'setnav tt-details-nav', role: 'navigation', 'aria-label': 'Thread settings' } }) : null,
      h('div', { class: 'setmain tt-details-scroll' },
        h('section', { class: 'tt-details-identity', id: elementId('tt-identity') }, h('div', { class: 'tt-details-icon' }, threadFace(o.thread, 68)),
          renameLocked ? h('h3', { class: 'display', text: o.thread.title }) : o.renaming ? h('div', { class: 'titlefield' }, kept(title)) : h('h3', {}, button([o.thread.title || 'New thread', icon.pencil(13)], beginRename, { class: 'chattitle tt-details-title', title: 'Rename thread', disabled: busy })),
          !iconLocked ? h('div', { class: 'tt-icon-choices', role: 'group', 'aria-label': 'Thread icon' }, ...threadIcons.map(([value, label]) => button(threadGlyph(value, 20), () => patch({ icon: value }), { class: 'iconbtn tt-icon-choice', 'aria-label': value === null ? 'Default icon' : `Use ${value.startsWith('glyph:') ? label : value} icon`, 'aria-pressed': String((o.thread.icon ?? null) === value), disabled: busy }))) : null),
        h('section', { class: 'tt-details-section' }, h('h3', { text: 'Who replies by default' }),
          h('div', { class: 'tt-default-choices', role: 'group', 'aria-label': 'Default agent' },
            button([icon.users(20), 'Nobody'], () => patch({ default: null }), { class: `chip tt-default-chip${!o.thread.default ? ' on' : ''}`, 'aria-pressed': String(!o.thread.default), disabled: busy }),
            ...o.thread.members.filter(m => catalog().some(a => a.id === m.persona)).map((m) => button([avatar(m.persona, 24), name(m.persona)], () => patch({ default: m.persona }), { class: `chip tt-default-chip${o.thread.default === m.persona ? ' on' : ''}`, 'aria-label': name(m.persona), 'aria-pressed': String(o.thread.default === m.persona), disabled: busy }))),
          !o.thread.default ? h('p', { class: 'tt-nobody-note', text: 'Nobody replies unless you @mention someone.' }) : null),
        h('section', { class: 'tt-details-section', id: elementId('tt-members') }, h('h3', { text: 'Members' }), ...o.thread.members.map((m) => h('div', { class: 'tt-member', key: m.persona },
          settingsRow({ as: 'div', lead: h('span', { class: 'run-member-face' }, avatar(m.persona, 40), memberTakingTurn(o.thread, m, o, running?.forMember(o.thread.id, m.persona)) ? h('span', { class: 'dot run-live', title: 'Turn in progress', role: 'img', 'aria-label': 'Turn in progress' }) : null), title: name(m.persona), sub: h('span', { class: 'tt-member-state' }, memberTakingTurn(o.thread, m, o, running?.forMember(o.thread.id, m.persona)) ? 'Working' : backgroundCount(m) ? 'Waiting' : m.last_spoke_at || o.messages.some((line) => line.author === m.persona) ? 'Active in this thread' : 'Hasn’t spoken yet', backgroundBadge(m)),
            right: m.persona === o.thread.default ? h('span', { class: 'tag', text: 'Default' }) : round(`Remove ${name(m.persona)}`, icon.close(12), () => patch({ remove: [m.persona] }), { disabled: busy }) }),
          h('div', { class: 'tt-member-config' }, configurationControl(m, 'engine'), configurationControl(m, 'model'), showThinking(m) ? configurationControl(m, 'effort') : null, running?.forMember(o.thread.id, m.persona) ? button('End session', () => running.requestEnd(running.forMember(o.thread.id, m.persona)), { class: 'quietlink run-member-end' }) : null),
          configurationOptions(m, 'engine'), configurationOptions(m, 'model'), showThinking(m) ? configurationOptions(m, 'effort') : null,
          !Object.hasOwn(m, 'model') ? h('p', { class: 'tt-configuration-note', text: 'Model settings need a runtime update.' }) : null)),
          h('h4', { class: 'kicker', text: 'Bring someone in' }), h('div', { class: 'tt-add-members' }, ...catalog().filter((a) => !o.thread.members.some((m) => m.persona === a.id)).map((a) => button([icon.plus(12), ` ${a.name}`], () => patch({ add: [a.id] }), { class: 'pillbtn', 'aria-label': `Add ${a.name}`, disabled: busy })))),
        h('section', { class: 'tt-details-section tt-details-actions', id: elementId('tt-manage') },
          !hideGroupedPin ? settingsRow({ title: o.thread.pinned ? 'Unpin thread' : 'Pin thread', lead: h('span', { class: 'icon-tile' }, icon.pin(18)), onclick: () => patch({ pinned: !o.thread.pinned }), props: { disabled: busy || !canPin } }) : null,
          ...detailItems,
          !archiveLocked ? settingsRow({ title: o.thread.archived ? 'Unarchive thread' : 'Archive thread', lead: h('span', { class: 'icon-tile' }, icon.folder(18)), onclick: () => patch({ archived: !o.thread.archived }), props: { disabled: busy } }) : null,
          !deleteLocked ? settingsRow({ title: 'Delete thread', lead: h('span', { class: 'icon-tile' }, icon.close(14)), onclick: () => { o.confirmDelete = true; o.focusDelete = true; redraw() }, props: { class: 'setrow tt-danger', disabled: busy } }) : null,
          o.confirmDelete && o.confirmDelete !== 'header' ? h('div', { class: 'tt-delete-confirm', role: 'group', 'aria-label': 'Confirm delete' }, h('p', { text: 'Delete this thread and its conversation? This cannot be undone.' }), button('Keep thread', () => { o.confirmDelete = false; redraw() }), button('Delete permanently', deleteThread, { class: 'pillbtn tt-danger', disabled: busy })) : null),
        renderPluginSurface('details'),
        o.error ? errorBanner({
          message: failureSentence(o.error),
          surface: 'thread-details',
          page: 'Thread › Details',
          inThread: !o.creating && !o.createFailed && !o.readFailed && o.error !== 'This thread was deleted.',
          thread: o.thread,
          panel: sidePanel ? 'side' : 'main',
          onSent: () => { o.error = ''; o.deleteBlocked = null; if (st.open === o) chooseView(null) },
        }) : null)))
  }
  function emptyThread() {
    return h('div', { class: 'pane-body' }, registry.draw('app.overlay', { slot: 'player' }), emptyState({ object: 'speech', title: 'Good things start here.', body: 'Choose a conversation or start a new thread.' }))
  }
  function changeDraftPrompt(o) {
    const revision = o.changingDraft
    if (!revision || !agentDraftController.visibleRows(o.thread.id).some(d => d.draft === revision.draft && d.rev === revision.rev)) return null
    return o.thread.default ? `Tell ${name(o.thread.default)} what to change` : 'Say what to change'
  }

  function connectionNotice(o) {
    if (!o.connection) return null
    return h('div', { class: `noticerow warn tt-connection${o.connectionDown ? ' is-down' : ''}`, role: 'status' },
      h('span', { class: 'noticerow-dot', 'aria-hidden': 'true' }),
      h('span', { class: 'tt-connection-text', text: o.connection }),
      o.connectionDown ? button('Try again', () => wakeOpen({ resync: true, manual: true }), { class: 'noticerow-act tt-connection-retry' }) : null)
  }

  function limitNotice(o, defaultMember) {
    if (o.connection || !defaultMember?.engine) return null
    // Do not duplicate the failed-turn limit card already visible in this thread.
    if ((o.marks ?? []).some((m) => m.persona === defaultMember.persona && (m.kind === 'limit' || m.failureKind === 'limit'))) return null
    const all = providerCatalog()
    const provider = all.find((p) => p.id === defaultMember.engine)
    const hasOtherProvider = all.some((p) => p.connected && p.id && p.id !== defaultMember.engine)
    const info = providerLimitNotice(provider, { hasOtherProvider })
    if (!info) return null
    return h('div', { class: 'noticerow warn tt-limit-notice', role: 'status' },
      h('span', { class: 'noticerow-dot', 'aria-hidden': 'true' }),
      h('span', { class: 'tt-limit-notice-text', text: info.text }),
      info.canSwitchModel ? button('Choose another model', () => openConfiguration(), { class: 'noticerow-act tt-limit-switch' }) : null)
  }

  function thread() {
    const o = st.open
    if (!o) return emptyThread()
    if (st.manage) return details()
    const renameLocked = threadLocked(o.thread, 'rename')
    const threadGroup = groupForThread(o.thread)
    const canPin = canPinThread(o.thread, threadGroup)
    const headerMenuAnchor = st.wide ? `[data-panel="${sidePanel ? 'side' : 'main'}"] [aria-label="Thread actions"]` : '[aria-label="Thread actions"]'
    const closeHeaderMenu = () => { if (o.headerMenu) { o.headerMenu = false; redraw() } }
    const archiveLocked = threadLocked(o.thread, 'archive'), deleteLocked = threadLocked(o.thread, 'delete')
    o.branches = st.threads.filter((row) => row.branched_from?.reply && row.branched_from.thread === o.thread.id)
    syncTasks(o)
    const defaultMember = o.thread.members.find((m) => m.persona === o.thread.default)
    const unmatched = [...o.permissions.values()].filter((p) => !o.messages.some((m) => m.id === p.message_id))
    const closeMenu = (act) => () => { o.headerMenu = false; act(); redraw() }
    const headerContext = { thread: o.thread, state: o, open, patch, view: currentView(),
      selectView: chooseView, backButton: historyButton, panel: sidePanel ? 'side' : 'main', wide: st.wide }
    const controls = placement => registry.draw('thread.header.action', {
      ...headerContext, slot: 'control', placement, closeMenu: () => { o.headerMenu = false; redraw() },
    })
    const header = chatHeader({ wide: st.wide,
      back: o.extensionView ? null : historyButton() ?? (st.wide ? null : round('Back to threads', icon.chevronLeft(20), () => { close(); refreshList(); redraw() }, { class: 'iconbtn ghost tt-back' })),
      face: threadFace(o.thread, st.wide ? 42 : 40), onIdentity: showDetails, identityTitle: 'Thread details',
      title: o.thread.title || 'New thread', subtitle: null,
      onRename: renameLocked ? null : beginRename, renameLabel: 'Rename thread', titleField: o.renaming ? kept(title) : null,
      titleProps: { class: `${st.wide ? 'chattitle' : 'headtitle'} tt-title` },
      props: { class: `${st.wide ? 'chat-head' : 'thread-head'} tt-head` },
      actions: [...(sidePanel ? side().controls().slice(0, 2) : [headerActionsSlot(o, controls), taskIndicator()]),
        round('Thread actions', icon.dots(20), () => { const next = !o.headerMenu; clearMenus(); o.headerMenu = next; redraw() }, { class: 'iconbtn ghost', 'aria-expanded': String(Boolean(o.headerMenu)) }),
        sidePanel ? side().controls().at(-1) : null] })
    const chosenModel = defaultMember?.engine && composerModel(defaultMember, o.messages, providerCatalog())
    const composerProv = defaultMember?.engine ? providerCatalog().find((p) => p.id === defaultMember.engine) : null
    const composerRawModel = defaultMember?.model ?? defaultMember?.default_model ?? null
    const composerResolved = composerProv?.id === 'antigravity' && isVariantModel(composerProv, composerRawModel)
      ? (resolveVariantModel(composerProv, composerRawModel, chosenModel?.effort) || composerRawModel)
      : composerRawModel
    const composerModelTip = defaultMember?.engine
      ? (composerProv?.id === 'antigravity' && isVariantModel(composerProv, composerResolved)
        ? `${stripEffortTag(listedModelName(composerProv, composerResolved)) || modelLabel(composerProv, composerResolved).name || composerResolved} · ${composerResolved}`
        : (modelTooltip(composerProv, composerResolved) || 'Agent’s default'))
      : ''
    const composerTitle = defaultMember?.engine
      ? chosenModel.title ?? `${name(defaultMember.persona)} · ${providerName(defaultMember)} · ${composerModelTip}${chosenModel.effort ? ` · Thinking: ${chosenModel.effort}` : ''} · Settings for this thread`
      : 'Providers & models'
    compose.field().__paintMention = decorateMention
    for (const node of compose.field().querySelectorAll?.('.mention') ?? []) decorateMention(node, node.textContent)
    const renderedComposer = compose.render({ sharedThread: true, record: { session_id: `thread:${o.thread.id}` }, agentId: o.thread.default,
      disabled: o.sending || o.loading || o.refreshing || o.readFailed || o.createFailed,
      readOnly: o.readFailed || o.sending || o.createFailed,
      requiresText: Boolean(o.replyTo?.thread),
      changePrompt: changeDraftPrompt(o),
      placeholder: (!o.messages.length && o.promptPlaceholder) || (o.thread.default ? `Message ${name(o.thread.default)}` : o.creating ? 'A little room for your thought…' : 'Write a thought, or @mention someone'),
      mentionPicker: st.mention ? h('div', { key: 'mentions', class: 'popover tt-mentions', role: 'listbox', 'aria-label': 'Mention an agent',
        'data-menu-inputs': '.draft, .tt-mention-button', onmenudismiss: () => { st.mention = null; redraw() } }, ...mentionChoices().map((a, i) => settingsRow({ title: a.name, sub: a.sub, lead: a.everyone ? icon.users(24) : avatar(a.id, 24), onclick: () => insertMention(a), props: { type: 'button', role: 'option', 'aria-selected': String(i === (st.mention.index ?? 0)), class: `setrow${i === (st.mention.index ?? 0) ? ' on' : ''}` } }))) : null,
      modelControl: modelPill({ label: chosenModel?.name ?? 'Providers & models', lead: defaultMember?.engine ? providerMark(defaultMember.engine, 14) : icon.users(14),
        title: composerTitle,
        disabled: Boolean(compose.dictating?.()) || o.loading || o.readFailed || o.creating || o.createFailed, onclick: () => openConfiguration(),
        props: { 'aria-label': 'Providers & models', 'aria-haspopup': 'dialog', 'aria-expanded': String(Boolean(o.configuration)) } }),
      mentionButton: round(st.mention ? 'Remove mention' : 'Mention an agent', '@', toggleMention, { class: `plusbtn tt-mention-button${st.mention ? ' on' : ''}`, onpointerdown: (e) => e.preventDefault(), disabled: o.sending || Boolean(compose.dictating?.()), 'aria-expanded': String(Boolean(st.mention)) }) })
    // Place player rows before asking for the bar: visible rows own playback.
    const pending = pendingRows(o).map(item => ({
      id: `pending-${item.body.submission_id}`, author: owner().id, kind: 'message',
      text: item.body.text, reply_to: item.body.reply_to, reply_source: item.body.reply_thread ? item.reply : null, attachments: item.attachments, queued: item,
    }))
    const messages = pending.length ? withPending(o.messages, pending) : withPending(o.messages, o.pending)
    const displayMessages = groupJoinNotices(withMarks(messages, o.marks), catalog())
    const isMessageVisible = (m) => {
      if (failedTurnInfo(m, { agentName: name, engineOf, providers: providerCatalog() })) return true
      const agent = m.kind !== 'system' && (o.thread.members.some((a) => a.persona === m.author) || catalog().some((a) => a.id === m.author))
      return !agent || showReply(o, m)
    }
    const placed = placePermissions(messages, displayMessages, unmatched, isMessageVisible)
    const shownMsgIds = new Set(displayMessages.map((m) => m.id))
    const trailingCards = (o.pendingCards ?? []).filter((c) => c.status === 'pending' && (!c.message_id || !shownMsgIds.has(c.message_id)))
    const onTrailingCardChange = ({ response }) => {
      if (response?.card?.id) applyThreadEvent(o, { type: 'card.updated', card: response.card })
      if (response?.message?.id && !o.messages.some((row) => row.id === response.message.id)) {
        applyThreadEvent(o, { type: 'message.done', message: response.message })
      }
      registry.emit('card.updated', { type: 'card.updated', thread: o.thread.id, card: response?.card })
      redraw()
    }
    const messageRows = [
      ...messageRuns(displayMessages, placed),
      ...trailingCards.map((c) => h('div', { class: 'line left tt-pending-card-line', key: `pc:${c.id}` }, renderCard(c, { scope: `thread:${o.thread.id}`, api: st.fixture ? null : transport, onStateChange: onTrailingCardChange }))),
      ...placed.trailing.map((p) => permission(p, { trailing: true })),
    ]
    const listeners = listeningFaces()
    o.listeningInset = listeningInset(o.listeners.size > 0, o.listeningInset, o.atEnd)
    return chatFrame({ wide: st.wide, props: { class: 'tt-thread', key: `thread:${o.thread.id}`, ...compose.dragProps() }, children: [
      st.fixture ? h('div', { class: 'tt-fixture' }, 'Design preview · sample conversation') : null,
      header,
      registry.draw('thread.header.action', { ...headerContext, slot: 'below' }),
      registry.draw('app.overlay', { slot: 'player' }),
      o.headerMenu ? menuSurface(h('div', { key: 'header-menu', class: 'popover tt-header-menu', role: 'menu' },
        side()?.available() && !o.creating && !o.createFailed ? settingsRow({ title: 'Open to the side', lead: icon.panelRight(18), onclick: closeMenu(() => side().openSide({ kind: 'thread', id: o.thread.id })) }) : null,
        sidePanel ? controls('menu') : null,
        sidePanel ? settingsRow({ title: 'Tasks', lead: icon.code(18), onclick: closeMenu(() => { o.tasksOpen = true; o.focusTasks = true }) }) : null,
        settingsRow({ title: 'Thread details', lead: icon.users(18), onclick: closeMenu(showDetails) }),
        canPin ? settingsRow({ title: o.thread.pinned ? 'Unpin thread' : 'Pin thread', lead: icon.pin(18), onclick: closeMenu(() => patch({ pinned: !o.thread.pinned })) }) : null,
        ...(!o.creating && !o.createFailed ? threadMenuItems(o.thread, 'header', { scope: 'header', anchor: headerMenuAnchor, close: closeHeaderMenu, group: threadGroup }) : []),
        !archiveLocked ? settingsRow({ title: o.thread.archived ? 'Unarchive thread' : 'Archive thread', lead: icon.folder(18), onclick: closeMenu(() => patch({ archived: !o.thread.archived })) }) : null,
        !deleteLocked ? settingsRow({ title: 'Delete thread', lead: icon.close(14), onclick: closeMenu(() => { o.confirmDelete = 'header'; o.focusDelete = true }) }) : null), { title: 'Thread actions', anchor: headerMenuAnchor, fallbackPlacement: 'center', close: closeHeaderMenu }) : null,
      renderPluginSurface('header'),
      o.confirmDelete === 'header' ? menuSurface(h('div', { key: 'header-confirm', class: 'popover tt-delete-confirm tt-header-confirm', role: 'dialog', 'aria-label': 'Confirm delete', onkeydown: (e) => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); o.confirmDelete = false; o.focusActions = true; redraw() } } },
        h('p', { text: 'Delete this thread and its conversation? This cannot be undone.' }),
        button('Keep thread', () => { o.confirmDelete = false; o.focusActions = true; redraw() }),
        button('Delete permanently', deleteThread, { class: 'pillbtn tt-danger', disabled: o.patching })), { title: 'Delete thread?', anchor: '[aria-label="Thread actions"]', close: () => { o.confirmDelete = false; redraw() } }) : null,
      h('section', { key: 'conversation', class: `tt-conversation pane-body${o.listeners.size ? ' has-listeners' : ''}`, inert: (o.extensionView && hasExtensionView(o.extensionView)) ? true : null, style: { '--tt-listening-inset': `${LISTENING_INSET}px` } },
        h('div', { class: 'msgs tt-stream', role: 'log', 'aria-label': 'Thread messages', style: { paddingBottom: o.dockHeight ? `${o.dockHeight + 10 + o.listeningInset}px` : '' }, 'aria-busy': String(o.loading || o.typing.size > 0), onscroll: (e) => {
          const was = o.atEnd, previous = o.scrollTop ?? e.target.scrollTop
          if (Math.abs(e.target.scrollTop - previous) > 1) { o.openingBoundary = null; o.replyAnchor = null; o.taskReplyAnchor = null; o.readingPosition = readingAnchor(e.target) }
          follow.scrolled(e.target); o.atEnd = follow.following(e.target); o.scrollTop = e.target.scrollTop
          if (o.atEnd && was === false && o.listeningInset && !o.listeners?.size) redraw()
          if (o.atEnd && was === false && !o.landing) markRead(o)
          if (e.target.scrollTop < previous && e.target.scrollTop < 160 && !o.landing) earlier()
        }, onwheel: () => { o.openingBoundary = null; o.taskReplyAnchor = null }, onpointerdown: () => { o.openingBoundary = null; o.taskReplyAnchor = null }, onkeydown: () => { o.openingBoundary = null; o.taskReplyAnchor = null } },
          h('div', { class: 'msgcol' },
            o.loading ? h('div', { class: 'tt-opening-note', role: 'status', text: 'Opening the latest messages…' }) : null,
            o.has_more || o.moreBusy ? h('div', { class: 'tt-history', key: 'history' },
              o.moreBusy ? h('div', { class: 'earlier tt-history-loading', role: 'status', text: 'Loading earlier…' }) : button('Earlier messages', () => earlier(), { class: 'earlier' }),
              o.historyError ? h('div', { class: 'muted tt-history-error', role: 'status' }, o.historyError, ' ', askAgentButton({
                message: o.historyError,
                surface: 'thread-history',
                action: 'Loading earlier messages',
                inThread: true,
                thread: o.thread,
                panel: sidePanel ? 'side' : 'main',
                variant: 'inline',
                compact: true,
                onSent: () => { o.historyError = '' },
              })) : null) : null,
            !o.loading && !messages.length ? emptyConversation({
              title: o.promptTitle || (o.thread.default ? `A new thread with ${name(o.thread.default)}` : 'A thread without an agent'),
              body: o.promptBody || (o.thread.default ? 'Start with a thought. Bring others in with @.' : 'Keep a note here, or tag an agent with @ to start a conversation.'),
              face: h('div', { class: 'tt-empty-icon' }, threadFace(o.thread, 68)),
            }) : null,
            ...messageRows,
            agentDraftController.view(o.thread.id))),
        chatDock(h('div', { class: 'tt-composer' },
          listeners,
          o.error ? errorBanner({
            message: o.error,
            surface: 'thread-banner',
            page: 'Thread',
            inThread: !o.creating && !o.createFailed && !o.readFailed && o.error !== 'This thread was deleted.',
            thread: o.thread,
            panel: sidePanel ? 'side' : 'main',
            actions: [
              o.createFailed
                ? button('Try creating again', () => create(o.thread.default, { promptTitle: o.promptTitle, promptBody: o.promptBody, placeholder: o.promptPlaceholder, draft: draft.value, source: o.replyTo?.thread ? o.replyTo : null }))
                : button('Refresh thread', () => open(o.thread.id)),
            ],
            onSent: () => {
              if (!o.createFailed && !o.readFailed && o.error !== 'This thread was deleted.') {
                o.error = ''
                o.deleteBlocked = null
              }
            },
          }) : null,
          connectionNotice(o),
          limitNotice(o, defaultMember),
          composingReply(), renderedComposer), compose.hint?.())),
      branchPanel(),
    ] })
  }

  function view(wide) {
    if (st.open) rememberReading(st.open)
    clearTimeout(awaitTimer); awaitTimer = null; awaitDue = Infinity
    for (const id of awaitingSince.keys()) if (!st.open || !memberGenerating(st.open, id) || !threadWaiting(st.open, id, name(id), 0)) awaitingSince.delete(id)
    st.wide = wide
    const shell = h('div', { class: `tt-shell${wide ? ` desk${collapsed() ? ' collapsed' : ''}` : ''}${st.open ? ' has-thread' : ''}` },
      wide ? rail() : null, wide ? sidebar?.view?.() ?? list() : !st.open ? list() : null,
      wide ? h('main', { class: 'pane', 'data-panel': 'main' }, thread()) : st.open ? thread() : null,
      !wide && !st.open ? nav() : null)
    if (st.open?.tasksOpen) {
      for (const child of shell.childNodes) if (child.nodeType === 1) child.setAttribute('inert', '')
      for (const overlay of taskPanel()) shell.appendChild(overlay)
    }
    if (st.open?.configuration) {
      for (const child of shell.childNodes) if (child.nodeType === 1) child.setAttribute('inert', '')
      for (const overlay of configurationSheet()) shell.appendChild(overlay)
    }
    return shell
  }
  function pane({ empty = false } = {}) {
    st.wide = true
    if (empty) return [emptyThread()]
    if (st.open) rememberReading(st.open)
    clearTimeout(awaitTimer); awaitTimer = null; awaitDue = Infinity
    const body = thread()
    if (st.open?.tasksOpen || st.open?.configuration) body.setAttribute('inert', '')
    return [body, ...(st.open?.tasksOpen ? taskPanel() : []), ...(st.open?.configuration ? configurationSheet() : [])]
  }
  function leanFaces() {
    // A DOM Range measures the real caret, including wrapped markdown and
    // mention decorations. Selection changes also call this after rendering.
    const field = compose.field(), selection = globalThis.getSelection?.()
    const shelf = dom.querySelector('.tt-listeners')
    if (shelf && selection?.rangeCount && field.contains?.(selection.focusNode)) {
      const range = document.createRange()
      range.setStart(selection.focusNode, selection.focusOffset); range.collapse(true)
      const rect = range.getClientRects()[0], box = field.getBoundingClientRect()
      if (rect && box.width) shelf.style.setProperty('--listener-lean', `${Math.max(-3, Math.min(3, ((rect.x - box.x) / box.width - .5) * 6))}px`)
    }
  }
  function afterRender() {
    let systemChanged = false
    for (const node of dom.querySelectorAll?.('.tt-system-text') ?? []) {
      if (!node.scrollHeight) continue
      const key = node.getAttribute('data-system-key')
      const long = node.scrollHeight > parseFloat(getComputedStyle(node).lineHeight) * 3 + 1
      if (long !== longSystemLines.has(key)) {
        if (long) longSystemLines.add(key); else longSystemLines.delete(key)
        systemChanged = true
      }
    }
    if (systemChanged) redraw()
    const list = dom.querySelector('.tt-list .scroll')
    observeLine(st.wide && collapsed() ? null : list?.querySelector('.tt-chats-line[data-line-layout]'))
    observeHeaderActions(sidePanel ? null : dom.querySelector('.tt-head .tt-header-actions[data-header-actions-layout]'))
    if (list && st.resetListScroll) { list.scrollTop = 0; st.resetListScroll = false }
    if (st.focusList) {
      const target = dom.querySelector(st.archived ? '[aria-label="Back to Chats"]' : '[aria-label="Thread list actions"]')
      if (target) { target.focus({ preventScroll: true }); st.focusList = false }
    }
    const sentinel = list?.querySelector('.tt-archive-more')
    if (sentinel !== archiveSentinel) {
      archiveObserver?.disconnect(); archiveObserver = null; archiveSentinel = sentinel
      if (sentinel && globalThis.IntersectionObserver) {
        archiveObserver = new IntersectionObserver(entries => {
          if (entries.some(e => e.isIntersecting) && sentinel.isConnected) { archiveObserver?.unobserve(sentinel); archiveSentinel = null; moreArchived() }
        }, { root: list, rootMargin: '0px 0px 500px 0px' })
        archiveObserver.observe(sentinel)
      }
    }
    selection.paint()
    gesture.paint()
    const focusField = (field, end = false, selection = null) => {
      if (!field?.isConnected || field.disabled || field.readOnly || field.getAttribute?.('contenteditable') === 'false') return false
      compose.changed?.()
      field.focus({ preventScroll: true })
      if (selection && Number.isInteger(selection.start)) draft.setSelectionRange(selection.start)
      else if (end) draft.setSelectionRange(draft.value.length)
      if (end && 'scrollTop' in field && 'scrollHeight' in field) field.scrollTop = field.scrollHeight
      return true
    }
    if (st.open?.focusDraftEnd || st.open?.focusDraft || st.open?.focusComposer) {
      const o = st.open, field = compose.field()
      const active = dom.activeElement ?? globalThis.document?.activeElement
      const modal = dom.querySelector?.('[role="dialog"], dialog, [aria-modal="true"], [role="menu"], [role="listbox"]')
      if (o.focusComposer) {
        const origin = o.focusComposerOrigin
        const moved = active && active !== origin && active !== dom.body && active !== field && active.isConnected
        if (!st.wide || moved || modal) o.focusComposer = false
        else if (field?.disabled || field?.readOnly || field?.getAttribute?.('contenteditable') === 'false') {
          if (o.readFailed || o.createFailed) o.focusComposer = false
        } else if (focusField(field)) o.focusComposer = false
      } else if (!modal && focusField(field, o.focusDraftEnd, o.focusDraftSelection)) {
        o.focusDraftEnd = false
        o.focusDraft = false
        o.focusDraftSelection = null
      }
    }
    if (st.open?.focusReplyDraft) { compose.field().focus({ preventScroll: true }); st.open.focusReplyDraft = false }
    leanFaces()
    if (st.open?.focusTasks) { dom.querySelector('.tt-tasks-panel h2')?.focus({ preventScroll: true }); st.open.focusTasks = false }
    if (st.open?.focusTasksReturn) { (dom.querySelector('.tt-tasks-button:not(:disabled)') ?? dom.querySelector('.tt-title'))?.focus({ preventScroll: true }); st.open.focusTasksReturn = false }
    if (st.open?.focusTaskRow) { dom.querySelector(`.tt-task-row[data-task=${JSON.stringify(st.open.focusTaskRow)}]`)?.focus({ preventScroll: true }); st.open.focusTaskRow = null }
    if (st.open?.configurationReturn) { dom.querySelector(`button[aria-label=${JSON.stringify(st.open.configurationReturn)}]`)?.focus({ preventScroll: true }); st.open.configurationReturn = null }
    if (st.open?.focusConfiguration) {
      const o = st.open, pane = dom.querySelector('.tt-configuration')
      pane?.querySelector('h2')?.focus({ preventScroll: true })
      o.focusConfiguration = false
    }
    if (st.open?.configurationFocus) { dom.querySelector(`button[aria-label=${JSON.stringify(st.open.configurationFocus)}]`)?.focus({ preventScroll: true }); st.open.configurationFocus = null }
    if (st.focusSearch) { dom.querySelector('.tt-search input')?.focus(); st.focusSearch = false }
    const dock = dom.querySelector('.tt-conversation .thread-dock')
    if (dock && st.open && dock.offsetHeight > 0 && st.open.dockHeight !== dock.offsetHeight) { st.open.dockHeight = dock.offsetHeight; redraw() }
    if (st.open?.focusDelete) { const confirm = dom.querySelector('.tt-delete-confirm'); if (st.open.confirmDelete !== 'header') confirm?.scrollIntoView({ block: 'nearest' }); confirm?.querySelector('button')?.focus({ preventScroll: true }); st.open.focusDelete = false }
    if (st.open?.focusActions) { dom.querySelector('[aria-label="Thread actions"]')?.focus({ preventScroll: true }); st.open.focusActions = false }
    if (st.open?.focusRename) { title.focus(); title.select(); st.open.focusRename = false }
    if (st.open?.focusDetails) { dom.querySelector('.tt-details-head h2')?.focus({ preventScroll: true }); st.open.focusDetails = false }
    if (st.open?.focusTitle) { dom.querySelector('.tt-title')?.focus({ preventScroll: true }); st.open.focusTitle = false }
    if (st.open?.focusChat) { dom.querySelector('.tt-title')?.focus({ preventScroll: true }); st.open.focusChat = false }
    const pane = dom.querySelector('.tt-stream')
    const o = st.open
    if (pane && o && o.visitId == null) {
      o.visitId = visitId()
      const place = readingPlaces.get(o.visitId)
      if (place?.id === o.thread.id) {
        o.atEnd = place.atEnd
        o.savedAnchor = place.atEnd ? null : place.anchor
        o.landing = false
        readingPlaces.delete(o.visitId)
      }
    }
    if (o?.readOnShow && visible() && o.atEnd !== false) { o.readOnShow = false; markRead(o) }
    const placeBoundary = (id) => {
      const boundary = [...pane.querySelectorAll('[data-unread-boundary]')].find((n) => n.getAttribute('data-unread-boundary') === id)
      if (!boundary) return false
      pane.scrollTop += layoutPixels(boundary.getBoundingClientRect().top - pane.getBoundingClientRect().top) - 56
      return true
    }
    follow.watch(pane)
    if (pane && o?.replyJump) {
      const anchor = { id: o.replyJump, offset: 96 }
      if (restoreAnchor(pane, anchor)) {
        const target = [...pane.querySelectorAll('[data-message-id]')].find((n) => n.getAttribute('data-message-id') === anchor.id)
        o.taskReplyAnchor = anchor; o.readingPosition = anchor; o.replyAnchor = null; o.highlightedReply = anchor.id; o.replyJump = null
        // Following a control hands off its focus. An address-bar visit just lands at the message.
        if (o.replyJumpFocus) target?.focus({ preventScroll: true })
        o.replyHighlightTimer = setTimeout(() => { if (st.open === o) { o.highlightedReply = null; redraw() } }, 2000)
        redraw()
      } else if (!o.moreBusy && !o.loading && !o.refreshing && (o.historyError || (!o.has_more && !o.gapBefore))) {
        o.error = o.historyError || (o.jumpKind === 'quote' ? 'This earlier message is no longer available.' : 'The reply that started this task is no longer available.')
        o.replyJump = null; redraw()
      }
      follow.release()
    }
    else if (pane && o?.taskReplyAnchor) { restoreAnchor(pane, o.taskReplyAnchor); o.readingPosition = o.taskReplyAnchor; o.replyAnchor = null; follow.release() }
    else if (pane && o?.savedAnchor && restoreAnchor(pane, o.savedAnchor)) { o.readingPosition = o.savedAnchor; o.savedAnchor = null; o.replyAnchor = null; o.landing = false; o.atEnd = false; follow.release() }
    else if (pane && o?.landAt) {
      const landed = placeBoundary(o.landAt) || restoreAnchor(pane, { id: o.landAt, offset: 96 })
      if (landed) {
        o.atEnd = pane.scrollHeight - pane.scrollTop - pane.clientHeight <= 2
        o.openingBoundary = o.atEnd ? null : o.landAt
        o.replyAnchor = null; o.landAt = null; o.landing = false
        if (o.atEnd) {
          follow.pin(pane)
          if (o.readOnShow || Number(o.thread?.unread) > 0) { o.readOnShow = false; markRead(o) }
        } else follow.release()
      }
    }
    else if (pane && o?.openingBoundary && placeBoundary(o.openingBoundary)) { o.replyAnchor = null; follow.release() }
    else if (pane && o?.replyAnchor) { restoreAnchor(pane, o.replyAnchor); o.readingPosition = o.replyAnchor; o.replyAnchor = null; follow.release() }
    else if (pane && o?.focusDraftCard) {
      const card = [...pane.querySelectorAll('.agent-draft-card')].find((n) => n.getAttribute('data-draft') === o.focusDraftCard)
      o.focusDraftCard = null
      if (card) {
        const paneRect = pane.getBoundingClientRect()
        const cardRect = card.getBoundingClientRect()
        if (paneRect.height && cardRect.height) {
          const dockInset = parseFloat(globalThis.getComputedStyle?.(pane)?.paddingBottom) || 0
          const visibleH = Math.max(0, pane.clientHeight - dockInset)
          const cardTop = pane.scrollTop + layoutPixels(cardRect.top - paneRect.top)
          const cardH = layoutPixels(cardRect.height)
          const dest = cardH + 24 <= visibleH
            ? Math.max(pane.scrollTop, cardTop + cardH - visibleH + 16)
            : Math.max(0, cardTop - 16)
          pane.scrollTop = dest
          o.atEnd = pane.scrollHeight - pane.scrollTop - pane.clientHeight <= 2
          if (o.atEnd) follow.pin(pane)
          else { follow.release(); o.readingPosition = readingAnchor(pane) }
        }
      }
    }
    else if (pane && o?.restoreTop !== undefined) { pane.scrollTop = o.restoreTop; delete o.restoreTop; follow.release() }
    else if (pane && o?.atEnd !== false) { follow.pin(pane); if (!o.loading) o.landing = false }
    if (pane && o) {
      o.scrollTop = pane.scrollTop
      if (o.atEnd === false && !o.replyAnchor) o.readingPosition = o.taskReplyAnchor ?? readingAnchor(pane)
      if (!o.readingObserver && typeof ResizeObserver !== 'undefined') {
        o.readingObserver = new ResizeObserver(() => {
          if (st.open !== o || o.atEnd !== false || o.landing || o.replyAnchor || o.savedAnchor || o.openingBoundary) return
          restoreAnchor(pane, o.readingPosition)
          o.scrollTop = pane.scrollTop
          o.readingPosition = readingAnchor(pane)
        })
        const column = pane.querySelector('.msgcol')
        if (column) o.readingObserver.observe(column)
      }
      if (!o.loading && !o.refreshing && !o.moreBusy && !o.contextScheduled && (o.replyJump || o.needsContext || o.gapBefore)) {
        o.contextScheduled = true
        requestAnimationFrame(() => setTimeout(() => { o.contextScheduled = false; if (st.open === o) earlier({ context: true }) }, 0))
      }
    }
    authors.watch(pane)
    if (o && !o.loading && !o.refreshing) o.quotes?.ensure(o.messages, o.has_more || Boolean(o.gapBefore))
    o?.prose?.watch(pane)
    o?.replySteps?.watch(pane)
  }
  function tick(active, { resync = false, backoff = false } = {}) {
    if (authExpired()) return
    const wakeBackoff = backoff || resync
    if (!active) {
      stopList()
      if (st.open && visible()) wakeOpen({ resync, backoff: wakeBackoff })
      return
    }
    ensureList(); listLink?.wake({ force: resync, backoff: wakeBackoff })
    wakeOpen({ resync, backoff: wakeBackoff })
    refreshCreationCards(st.open?.messages)
    if (st.open && (resync || Date.now() - (st.open.jobsReadAt ?? 0) >= 5000)) refreshJobs(st.open)
    if (!st.listLive && st.checked && (resync || Date.now() - st.refreshed > 15000) && !st.loading) load({ quiet: true })
  }
  function dirty() {
    const state = st.open
    if (!state) return false
    const context = { slot: 'below', thread: state.thread, state }
    return registry.entries('thread.header.action', context).some(entry => registry.invoke(entry, 'dirty', context))
  }
  function pause() { endRowPress(); clearMenus(); generation++; gesture.reset(); selection.disconnect(); clearReturn(); clearListeningTimers(st.open); clearTaskTimers(st.open); clearTimeout(st.open?.replyHighlightTimer); clearTimeout(st.open?.copyMessageTimer); if (st.open) st.open.copiedMessage = null; authors.disconnect(); st.open?.prose?.stop(); st.open?.replySteps?.watch(null); clearTimeout(awaitTimer); awaitTimer = null; stopStream(); stopList() }
  const uploadPreview = (file, name) => transport('POST', `${path(st.open.thread.id)}/attachments`, { name, size: file.size, type: file.type })
  function acceptExternalMessage(threadId, message) {
    if (!message?.id) return
    if (st.open?.thread.id === threadId) {
      applyThreadEvent(st.open, { type: 'message.done', message })
      st.open.atEnd = true
      const scroller = dom.querySelector?.('.tt-stream')
      if (scroller) follow.jump?.(scroller)
      redraw()
    }
    const row = st.threads.find((t) => t.id === threadId)
    if (row) {
      updateRow({ ...row, last: { id: message.id, author: message.author, at: message.at, text: message.text } })
    }
  }
  return { uploadPreview, acceptExternalMessage, st, load, agentDrafts, loadAgentDrafts, refreshAgents() { runtimeAgents = null; redraw() }, preview, open, close, create, list, showArchived, row: threadRow, activityRows, activityFace: t => threadFace(t, 36), activityInfo: t => {
    const state = threadSubtitle({ ...t, unread: 0 }, name, activityOptions(t))
    const groups = threadActivity(t, activityOptions(t))
    return { status: groups.asking.length ? 'Needs your input' : groups.working.length ? 'Working' : groups.waiting.length ? 'Waiting' : 'Quiet',
      secondary: state === 'Quiet' ? t.last?.text || 'Quiet' : state }
  }, catalog, view, pane, currentView, setView, afterRender, tick, wake: wakeOpen, offline, dirty, send, saveCompose, transferTo, receiveVisit: (id, visit) => visits.set(id, visit), mention, mentionKey, pause, defaultName: () => name(st.open?.thread.default) }
}
