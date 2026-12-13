import { syncFirstUse, usedControl } from './first-use.js'
import { welcomeScreen, untouchedHello, hasFirstMinuteGreeting } from './onboarding.js'
import { createQuickActions } from './quick-actions.js'
import { createSecretSettings } from './plugin-secrets.js'
import { isOwner, ownerInitial, setOwner } from './owner.js'
import { createProfiles, mountProfile } from './agent-profile.js'
import { audioSessionType } from './audio-session.js'
import { serviceProviders } from './page/services.js'
import { createPluginSettings } from './plugin-settings.js'
import { createPluginThemes } from './plugin-themes.js'
import { createPluginLoader } from './plugin-loader.js'
import * as sharedUI from './ui.js'
import * as chatUI from './chat-ui.js'
import { registerPage } from './page/registrations.js'
import { createCoreRegistry } from './core-registrations.js'
import { mount as mountFiles } from './page/files.js'
import { mount as mountAccounts } from './page/accounts.js'
import { mount as mountComposer } from './page/composer.js'
import { mount as mountTranscript } from './page/transcript.js'
import { mount as mountSettings } from './page/settings.js'
import { mount as mountLayout } from './page/layout.js'
import { mount as mountSheets } from './page/sheets.js'
import { mount as mountMarket } from './page/market.js'
import { menuSurface, createMenuSurfaces } from './menu-surface.js'
import { backTitle, createWorkspaceHistory, historyBackButton, historyShortcut } from './panel-history.js'
import { createAppModalHistory, isModalPath, modalFromURL, modalURL } from './app-modal-history.js'
import { settingsRow, agentProse, userBubble, messageFiles, stepFold, emptyConversation, panelHeader, settingsNav, segmentedControl, createMessageState, sheetHandle } from './chat-ui.js'
import { setAvatarColours } from './sessions.js'
import { recordFaceSlots } from './face-identity.js'
import { authenticatedFetch as fetch, authExpired, expireAuth, failureSentence } from './auth.js'
// Threads, Files, profiles and Activity share settings and page services.
// This adapter talks only to the app's /api; the broker token stays on the
// server. Thread records and detailed reply steps are normalized at their seams.
//
// It builds a screen whole on every change and applies it in place, through
// `morph()` in ui.js: one code path per row, and what reaches the DOM is only
// the difference. A stream tick that changes nothing visible touches nothing at
// all, so a row a finger is on is the same element a second later — a page that
// rebuilt itself on every snapshot had a tap land on a node that no longer
// existed, twice, and a phone is worse at that than a test is.
//
// A list says which row is which with `key`, so a row that moves up the list
// moves rather than being rebuilt around whatever is at that position.

import { blockView, toolSummary, foldFacts, foldsAsStep, contextWords, compactionWords, modelShortName } from './transcript.js'
import { richField, readField, caretPoint, setMarkdown } from './compose.js'
import { createFiles, folderView, fileView, fitPreviewTables, addSheet, parseFilesPath, listFromURL, filesHref, FILES_LOCATION_HIDDEN, isFolder, nameOf as fileNameOf, resolveOf, missingSentence, externalHref, vaultUrlRef, formatText, uploadAccept, ROOT_LOOK, parentOf, drawnTypeOf, bytesAre, downloadHref, sameFileAddress, linkTarget } from './files.js'
import { createActivity } from './activity.js'
import { createApps, canFrame, buildAppThread, appURL, pluginAppRoot, findAppByURL, missingAppMessage } from './apps.js'
import { SETTINGS_SECTIONS, settingsHome } from './app-shape.js'

import { createThreads } from './threads.js'
import { threadHref, threadFromPath } from './thread-opening.js'
import { sessionFromAddress, rememberedSession, importedThreadId } from './imported-threads.js'
import { createRunning } from './running.js'
import { createPicker, pickerSheet } from './filepicker.js'
import { setFileLinks, setVaultUrls, anchorOf } from './markdown.js'
import { sentenceOf } from './link.js'


import { departureLine } from './asks.js'
import { createStore, fileShortcuts, toggleFileShortcut } from './store.js'

import { createSchedules, schedulePanel } from './schedules.js'
import { createNotifications } from './notifications.js'
import { createPendingCards, renderCard } from './reply-cards.js'
import { createWhatsNew, createWhatsNewActions } from './whats-new.js'
import { createTheme } from './theme.js'
import { agentLook, createAgents, providerGlyph, longAgo } from './sessions.js'
import { connectedCount, providerRows, providerDetail, loginView, listedModelName } from './providers.js'
import { providerMark } from './marks.js'
import { createProviderSignIn } from './provider-sign-in.js'
import { githubView, githubNotice, returnFrom, manifestForm, orgView, orgApps, offersOrgs, orgLogin, installOrg } from './integrations.js'
import { composerKeys } from './keys.js'
import { createAttachments, addFile, addInterruptedUpload, removeAttachment, clearAttachments, restoreAttachments, markProgress, markStored, markFailed, stored, heldFiles, uploading, isVideoName, tooBig, bytes, carriesFiles, filesFrom } from './attach.js'
import { startResumableUpload, reconcileUploads, cancelServerUpload } from './uploads.js'

import { markdown, strip } from './markdown.js'
import { copyText } from './clipboard.js'
import { appFrame, sameFrame } from './viewport.js'
import { layoutPixels, uiScale } from './scale.js'
import { createAppHostBridge, openSurface, consumePendingAppDraft } from './app-bridge.js'
import { renderPanel, itemDescriptor, itemHref, itemFromURL, placeHref, placeFromURL, panelAncestors, sideFromURL, withSide, migratePanelURL } from './panel-items.js'
import { createPanels, panelDOM, itemKey, readPanels } from './panels.js'
import { mount as mountConversation } from './page/conversation.js'
import { mountSidePanel } from './page/side-panel.js'
import { closeImageView } from './image-view.js'
import { closeVisualView } from './reply-visuals.js'

import { h, morph, kept, blob, icon, wave, loamMark, on as onNode } from './ui.js'
import { configureErrorHandoff, createErrorTracker, askAgentButton, errorBanner, errorActions, errorThreadTitle, beginErrorRenderPass, endErrorRenderPass, recordFailedRequest, recordServerReachable } from './error-handoff.js'

const lastClassicSession = rememberedSession()
const store = createStore()
let appHostBridge = null
const theme = createTheme(undefined, { changed: () => { schedule(); appHostBridge?.sync() }, onSaved: () => pluginLoader?.refresh() })
theme.apply()

const root = document.getElementById('app')
const menuSurfaces = createMenuSurfaces(root)

const state = {
  screen: 'home', // The main controller's view, including while the phone shows its list.
  // Shared settings, attachments, Running now, Files controls and integrations.
  sheet: null,
  agents: createAgents([]), // the host's agents: id, name — see sessions.js
  agentsReady: false,
  providers: [],
  profileAgent: null,
  profileTab: 'activity',
  // What the composer is carrying, and the host's cap on it. The attachments
  // belong to the chat that is open and go with it when it closes.
  attach: createAttachments(),
  maxAttachmentBytes: null,
  maxVideoBytes: null,
  resumableMaxBytes: null,
  resumableChunkBytes: null,
  resumableAvailableBytes: null,
  largeFileThresholdBytes: null,
  dragging: false,
  brokerState: '',
  brokerDown: false,
  agentAvailability: null,
  attentionPersona: null,
  loamVersion: '',
  // The desktop layout: three columns at 1100px and above, the phone's screens
  // below it. `wide` is read from the window on every draw rather than stored,
  // so a window dragged across the threshold is one redraw and not a listener
  // that has to remember which side it was on.
  wide: false,
  collapsed: store.sidebarHidden,
  navigator: 'chats', // The active place and its list. Links can open any item here.
  mainItem: null, // typed panel identity, independent of the navigator
  // The + menu, where the desktop draws it: a popover anchored above the +,
  // with two sub-pages it drills into. The phone draws the same content as the
  // + sheet, so below the width threshold this stays `null` and `state.sheet`
  // carries the page instead. `null` | { page: 'root' | 'model' | 'effort' }
  pop: null,
  // GitHub, the first integration: the broker's state as it last answered
  // (`data`), whether this broker has no such route (`missing`), the pill
  // that is going (`busy`), the broker's sentence for the last refusal
  // (`error`), the disconnect's one question (`confirm`) and its three links
  // afterwards (`links`), and an install address the register answer carried
  // (`installUrl`, or `orgInstall` — `{org, url}` — when the app it registered
  // is an organization's). `at` is the card the error and the done line are
  // drawn on: `github` for the first app's, an org's login for its own, and
  // `connect` for the Connect an organization card, whose form is `connect`.
  // See `loadGithub()`.
  github: { loaded: false, data: null, accounts: null, accountsError: '', missing: false, busy: null, error: '', done: '', at: 'github', confirm: false, links: null, installUrl: null, orgInstall: null, connect: false },

  // Whether the draft is open in the full-screen editor. The owner, 2026-09-25:
  // "Have an option in the text box to open a bigger full screen view to work on
  // the message that makes it easier to work on longer prompts." The draft
  // itself is not in here — there is one draft and it is the composer's field;
  // this is only whether the big one is drawn over the top of everything.
  editor: false,
  // Whether the composer's field has the caret, for the one thing that is drawn
  // from it: the expand glyph in the field's corner, which shows while a person
  // is writing and is gone from an empty box nobody is in.
  draftFocused: false,
  // The notice row inside the composer, as it was last drawn — `{ id, tone,
  // dot, text, until }` — so a row whose notice has cleared can shrink away
  // rather than vanish. `until` is set when it starts to leave. See `noticeRow()`.
  lastNotice: null,
}

// The width the desktop layout starts at, from the handoff: "minimum window
// width to implement: ~1100px". Below it the phone's screens stand unchanged.
const WIDE = 1100

// The page's session has ended (auth.js): Loam's sign-in look, from what the
// page already holds (its stylesheets and the mark drawn in place), since
// nothing behind the login can be fetched any more. Until 0.2.1 it was a bare
// line and a link.
function signInAgain() {
  return h('main', { class: 'signin-again', key: 'screen:signin-again' },
    h('div', { class: 'signin-again-sheet' },
      loamMark(52),
      h('h1', { class: 'display', text: 'Your session has ended' }),
      h('p', { class: 'signin-again-intro', text: 'Sign in again to carry on. Your agents kept working.' }),
      h('a', { class: 'pillbtn primary', href: globalThis.location?.href ?? '/', text: 'Sign in again' })))
}

function isWide() {
  const query = globalThis.matchMedia?.(`(min-width: ${WIDE}px)`)
  if (query) return Boolean(query.matches)
  return (globalThis.innerWidth ?? 0) >= WIDE
}

let dirty = false

// A redraw waits for the next frame, because a screen is drawn whole and there
// is no point drawing it twice between two of them.
//
// **A frame is not promised, and this is a page that lives on a phone.** A tab
// in the background, a screen that has gone off, a page restored from the
// back/forward cache: each can leave a `requestAnimationFrame` callback
// unrun. With `dirty` already set, every later `schedule()` — a stream tick,
// the heartbeat, coming back to the tab — returns at the first line, and the
// page never draws anything again until it is reloaded. So the frame is raced
// against a timer, and whichever arrives first draws, once.
const FRAME_WAIT = 250

function schedule() {
  if (dirty) return
  dirty = true
  requestAnimationFrame(draw)
  setTimeout(draw, FRAME_WAIT)
}

function draw() {
  if (!dirty) return
  dirty = false
  render()
}

// ------------------------------------------------------------------- the api

async function api(method, path, body, { signal, quiet = false } = {}) {
  let res
  try {
    res = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? {} : { 'content-type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    })
  } catch (networkErr) {
    if (!quiet && networkErr?.name !== 'AbortError' && !authExpired()) {
      recordFailedRequest({ method, path: `/api${path}`, status: 0, message: networkErr?.message || 'Network error', networkError: true })
    }
    throw networkErr
  }
  const text = await res.text()
  let parsed = null
  try {
    parsed = text === '' ? null : JSON.parse(text)
  } catch {
    parsed = null
  }
  if (!res.ok) {
    // The broker's own words, whatever it refused for — a cap, a provider that
    // is not wired, a session it does not have. Never one of this app's.
    const sentence = failureSentence(sentenceOf(parsed) ?? text ?? `${method} ${path} failed`, res.status)
    const err = new Error(sentence)
    err.status = res.status
    err.body = parsed
    err.method = method
    err.path = `/api${path}`
    if (!quiet) {
      recordFailedRequest({ method, path: `/api${path}`, status: res.status, message: sentence })
    }
    throw err
  }
  recordServerReachable()
  if (path === '/system/persona' && parsed && Object.hasOwn(parsed, 'persona')) {
    state.attentionPersona = parsed.persona || null
  }
  if ((path === '/update' || path === '/update/check') && parsed?.current?.version) {
    state.loamVersion = parsed.current.version
  }
  if (!['GET', 'HEAD'].includes(method)) {
    pluginLoader?.refresh()
    if (path.startsWith('/plugins/quick-actions')) quickActions.refresh()
    if (/^\/plugins\/[^/]+\/secrets\//.test(path)) registry.emit('plugin.secrets.changed', { id: path.split('/')[2] })
    if (/^\/plugins\/[^/]+\/settings$/.test(path)) registry.emit('plugin.settings.changed', { id: decodeURIComponent(path.split('/')[2]), values: parsed?.values ?? {} })
    // A shared key changed (API keys): every plugin that uses it hears so.
    if (path.startsWith('/keys/')) for (const user of parsed?.plugins ?? []) registry.emit('plugin.secrets.changed', { id: user.id })
  }
  return parsed
}


// Lazy getters preserve initialization order without duplicating a state owner.
const modules = Object.create(null)
const moved = Object.fromEntries(Object.entries({
  files: "directoryView sheetFiles filesControllers restoreFilePlace herePath files filesUploadChooser chooseUpload fileField fileNameField fileFieldFor goFiles proceedThen openFileRef refNotice vaultUrls picker pickFromFiles applyTool embeds embedFor loadEmbed fileDictation filesScreen filesHome",
  accounts: "loadGithub githubStep keepGithub setupGithub connectOrg installGithub refreshGithub disconnectGithub githubReturn providerSignIn connectKeys orgField orgAppField",
  composer: "DRAFT_MAX_PX MAC draft editorDraft openEditor closeEditor sendFromEditor fileChooser imageChooser growDraft submitDraft attachStrip chipSub loginNotice activeThread composer expandGlyph editorNodes menuPage menuRootOf menuOpen openPage openMenu togglePlus closeMenus composerMenu menuRow menuSheet menuGroups menuPopover",
  transcript: "lineKeys lineCount keyOf MINE_MAX_PX MINE_SLACK_PX fitMine COPIED_MS copied copyWithCue copyButton stepItems stepChildren itemNode foldCard stepNode askLine openBlocks longToolDetails toggleOpen toolNode toolDetail fitToolOutputs answeredLine openTurns toggleTurn turnModelName turnFacts turnLine",
  settings: "backInSettings settingsBody settingsSheet settingsItems settingsDialog settingsPlugins settingsAppearance settingsNotifications settingsChats goSettings settingsBack settingsHead tile settingsRoot settingsFiles settingsAgents settingsProviders settingsApiKey settingsAccount settingsConnections settingsWhatsNew settingsAbout apiKeys settingsProvider usageCard providersWarn integrationsWarn listWords settingsIntegrations githubOutcome connectCard githubCard GH_PILLS githubPills githubConfirm githubLinks openReviewerSettings",
  layout: "nav profileScreen profileBody desk rail filesList listColumn setCollapsed mainPane profilePane filesPane",
  sheets: "openSheet closeSheet sheetTop SHEET_SETTLE_MS pickerNodes filesSheetNodes sheetNodes",
  market: "backMarketOverlay marketCards marketState openMarket openMarketInstall openLinkInstall marketNodes marketInstallNodes marketSync marketDoor marketFindMore marketLinkDoor loadMarket"
}).flatMap(([group, names]) => names.split(' ').map(name => [name, group])))
const sendKeys = composerKeys({ api, changed: () => schedule(), initial: globalThis.__loamAppearance?.sendKey ?? null })
const notifications = createNotifications({ api, changed: () => schedule() })
const pendingCards = createPendingCards({
  api,
  changed: () => schedule(),
  agentName: id => state.agents.list.find(a => a.id === id)?.name ?? (id ? id[0].toUpperCase() + id.slice(1) : 'Loam'),
  openThread: threadId => {
    if (!threadId) return
    closeSheet()
    state.screen = 'threads'
    threads.open(threadId)
    schedule()
  },
  openGithub: () => goSettings('integration', 'github'),
})
const whatsNewActions = createWhatsNewActions({
  getAgents: () => state.agents.list,
  getCatalog: () => threads.catalog?.() ?? [],
  getAttentionPersona: () => state.attentionPersona,
  isAgentsReady: () => state.agentsReady || Boolean(threads.st.fixture),
  loadAgents: () => loadAgents(),
  closeSheet: () => closeSheet(),
  leaveModal: () => appModalHistory.leave(),
  goSettings: section => goSettings(section),
  openPlace: id => openPlace(id),
  browseFiles: (root, path) => browseFiles(root, path),
  openMarket: () => page.openMarket(),
  createThread: (persona, options) => threads.create(persona, options),
  schedule: () => schedule(),
})
const whatsNew = createWhatsNew({
  api,
  theme,
  changed: () => schedule(),
  openSettings: target => goSettings(target),
  showMe: target => whatsNewActions.showMe(target),
  askAgent: prompt => whatsNewActions.askAgent(prompt),
})
const shell = Object.defineProperties({}, {
  sendKeys: { get: () => sendKeys },
  notifications: { get: () => notifications },
  pendingCards: { get: () => pendingCards },
  whatsNew: { get: () => whatsNew },
  workspaceHistory: { get: () => workspaceHistory },
  recordSide: { get: () => recordSide },
  browseFiles: { get: () => browseFiles },
  openPlace: { get: () => openPlace },
  pushAddress: { get: () => pushAddress },
  backAction: { get: () => backAction },
  backButton: { get: () => backButton },
  followPanelAddress: { get: () => followPanelAddress },
  openModalAddress: { get: () => openModalAddress },
  panels: { get: () => panels },
  panelId: { get: () => 'main' },
  panelDOM: { get: () => panelDOM('main') },
  panelHosts: { get: () => () => [page, sidePanel.host] },
  hasFileDraft: { get: () => hasFileDraft },
  deleteWorkspaceFile: { get: () => deleteWorkspaceFile },
  recordingAny: { get: () => () => [page, sidePanel.host].some(host => ['draft', 'editor', 'file'].some(target => host.fieldActivity(target)?.phase === 'recording')) },
  provide: { get: () => provide },
  fieldActivity: { get: () => target => registry.draw('composer.tool', { slot: 'state', target, host: page }).at(-1) ?? null },
  audioSessionType: { get: () => audioSessionType },
  agentLook: { get: () => agentLook },
  onNode: { get: () => onNode },
  h: { get: () => h },
  icon: { get: () => icon },
  kept: { get: () => kept },
  wave: { get: () => wave },
  morph: { get: () => morph },
  authExpired: { get: () => authExpired },
  fetch: { get: () => fetch },
  fileNameOf: { get: () => fileNameOf },
  menuSurface: { get: () => menuSurface },
  markdown: { get: () => markdown },
  readField: { get: () => readField },
  caretPoint: { get: () => caretPoint },
  setMarkdown: { get: () => setMarkdown },
  longAgo: { get: () => longAgo },
  registry: { get: () => registry },
  commands: { get: () => coreScope.commands },
  pluginLoader: { get: () => pluginLoader },
  pluginSettingsUI: { get: () => pluginSettingsUI },
  markdown: { get: () => markdown },
  lastClassicSession: { get: () => lastClassicSession },
  store: { get: () => store },
  theme: { get: () => theme },
  root: { get: () => root },
  menuSurfaces: { get: () => menuSurfaces },
  appModalHistory: { get: () => appModalHistory },
  state: { get: () => state },
  WIDE: { get: () => WIDE },
  isWide: { get: () => isWide },
  dirty: { get: () => dirty, set: value => { dirty = value } },
  FRAME_WAIT: { get: () => FRAME_WAIT },
  schedule: { get: () => schedule },
  draw: { get: () => draw },
  api: { get: () => api },
  activityOptions: { get: () => activityOptions },
  activity: { get: () => activity },
  profileActivity: { get: () => profileActivity },
  profiles: { get: () => profiles },
  quickActions: { get: () => quickActions },
  changedAgent: { get: () => changedAgent },
  settingsProfiles: { get: () => settingsProfiles },
  settingsProfileUI: { get: () => settingsProfileUI },
  engineerActivity: { get: () => engineerActivity },
  profileUI: { get: () => profileUI },
  schedulePanel: { get: () => schedulePanel },
  messageState: { get: () => messageState },
  longMine: { get: () => longMine },
  running: { get: () => running },
  threads: { get: () => threads },
  apps: { get: () => apps },
  goApps: { get: () => goApps },
  appsScreen: { get: () => appsScreen },
  importRequest: { get: () => importRequest, set: value => { importRequest = value } },
  openImportedSession: { get: () => openImportedSession },
  goChats: { get: () => goChats },
  goActivity: { get: () => goActivity },
  activityReturn: { get: () => activityReturn, set: value => { activityReturn = value } },
  openPhoneActivity: { get: () => openPhoneActivity },
  returnFromActivity: { get: () => returnFromActivity },
  activityScreen: { get: () => activityScreen },
  activityPanel: { get: () => activityPanel },
  schedules: { get: () => schedules },
  loadHealth: { get: () => loadHealth },
  runNotice: { get: () => runNotice },
  loadAgents: { get: () => loadAgents },
  loadProviders: { get: () => loadProviders },
  loadLimits: { get: () => loadLimits },
  goHome: { get: () => goHome },
  goProfile: { get: () => goProfile },
  closeThread: { get: () => closeThread },
  saveDraft: { get: () => saveDraft },
  chooseFiles: { get: () => chooseFiles },
  picked: { get: () => picked },
  intake: { get: () => intake },
  dragProps: { get: () => dragProps },
  intakeFor: { get: () => intakeFor },
  reconcileComposerUploads: { get: () => reconcileComposerUploads },
  resumePickedAttachment: { get: () => resumePickedAttachment },
  cancelInterruptedAttachment: { get: () => cancelInterruptedAttachment },
  attachStoredFile: { get: () => attachStoredFile },
  hasActiveResumableUploads: { get: () => hasActiveResumableUploads },
  put: { get: () => put },
  render: { get: () => render },
  landOnFragment: { get: () => landOnFragment },
  visual: { get: () => visual },
  frame: { get: () => frame, set: value => { frame = value } },
  viewportNumbers: { get: () => viewportNumbers },
  fitViewport: { get: () => fitViewport },
  cameBack: { get: () => cameBack },
  swallow: { get: () => swallow },
  pageHeartbeat: { get: () => pageHeartbeat },
  loginHeartbeat: { get: () => loginHeartbeat },
  landedThread: { get: () => landedThread },
  landedOn: { get: () => landedOn }
})
const provide = serviceProviders(modules, schedule)
const calls = new Map()
const page = new Proxy(shell, {
  get(target, name) {
    if (!(name in moved)) return target[name]
    const part = modules[moved[name]]
    if (part) return part[name]
    if (!calls.has(name)) calls.set(name, (...args) => modules[moved[name]][name](...args))
    return calls.get(name)
  },
  set(target, name, value) {
    const part = name in moved ? modules[moved[name]] : target
    part[name] = value; return true
  },
})

const registry = createCoreRegistry({ changed: schedule, failed: (id, error) => pluginLoader?.failed(id, error) })
let pluginLoader = null
let pluginSettingsUI = null
const coreScope = registry.scope({ id: '@core' })
const activityOptions = { registry, api, redraw: schedule, agents: () => state.agents.list,
  avatar: (id) => blob(agentLook(id, state.agents), { size: 36, font: 16, className: 'activity-avatar' }),
  openRef: (ref) => page.openFileRef(ref, null, null, { panel: 'main' }),
  chats: (agent) => threads.activityRows(agent),
  chatFace: record => threads.activityFace(record),
  chatInfo: record => threads.activityInfo(record),
  openChat: record => openActivityThread(record.id),
  resources: () => running.resourcesView(),
  currentWork: jobs => running.inlineView(jobs),
  providers: () => state.providers,
  openThread: id => openActivityThread(id),
}
const activity = createActivity(activityOptions)
const profileActivity = createActivity({ ...activityOptions, scoped: true })
const engineerActivity = createActivity({ ...activityOptions, scoped: true })
const quickActions = createQuickActions({ api, redraw: schedule })
let agentsRequest = null, agentRosterRevision = 0
const changedAgent = (agent, info = {}) => {
  if (!agent) return
  agentRosterRevision++
  recordFaceSlots([agent])
  const prevId = info?.previousId || agent.renamed_from || null
  const renamed = Boolean(prevId && prevId !== agent.id)
  const matchId = renamed ? prevId : agent.id
  const rows = state.agents.list
  const nextRows = agent.archived
    ? rows.filter(row => row.id !== agent.id && (!renamed || row.id !== prevId))
    : rows.some(row => row.id === matchId || row.id === agent.id)
      ? rows.filter(row => !renamed || row.id !== agent.id)
          .map(row => row.id === matchId ? { ...(row.faceSlot !== undefined ? { faceSlot: row.faceSlot } : {}), ...agent } : row)
      : [...rows, agent]
  state.agents = createAgents(nextRows)
  if (renamed) {
    if (state.profileAgent === prevId) {
      state.profileAgent = agent.id
      if (state.mainItem?.kind === 'profile' && state.mainItem.id === prevId) {
        state.mainItem = { ...state.mainItem, id: agent.id }
        const cur = workspaceHistory.current('main')
        if (cur?.data?.item?.kind === 'profile' && cur.data.item.id === prevId) {
          cur.data.item = { ...cur.data.item, id: agent.id }
          cur.href = itemHref(cur.data.item)
          workspaceHistory.save()
          globalThis.history?.replaceState?.(globalThis.history.state, '', cur.href)
        }
      }
      profileActivity.filter('agent', agent.id)
      schedules.load(agent.id)
    }
    if (state.sheet?.detail?.kind === 'agent' && state.sheet.detail.id === prevId) {
      state.sheet = { ...state.sheet, detail: { ...state.sheet.detail, id: agent.id } }
      engineerActivity.filter('agent', agent.id)
      schedules.load(agent.id)
    }
    sidePanel.onAgentRenamed?.(prevId, agent.id)
    threads.load({ quiet: true })
    sidePanel.threads.load({ quiet: true })
  }
  threads.refreshAgents()
  sidePanel.threads.refreshAgents()
  loadAgentAvailability(true)
}

const profiles = createProfiles({ api, redraw: schedule, changedAgent })
const profileUI = mountProfile(page)
const settingsProfiles = createProfiles({ api, redraw: schedule, changedAgent })
const settingsProfileUI = mountProfile(page, { controller: settingsProfiles, activity: engineerActivity })
const messageState = createMessageState()
const longMine = messageState.long
const running = createRunning({ api, redraw: schedule, agents: () => state.agents.list, providers: () => state.providers,
  openPanel: () => { if (state.sheet?.kind !== 'activity') goActivity() },
  openConversation: (row) => { if (row.kind === 'thread') openActivityThread(row.threadId); else openImportedSession(row.id) },
})
const threads = mountConversation(page, { messageState, dom: panelDOM('main'),
  navigate: (item) => panels.openMain(item),
  visible: () => isWide() || workspaceHistory.state.front === 'main',
  missing: recoverMissingThread,
  archiveAddress: value => {
    if (!value) return workspaceHistory.go(-1, 'list')
    workspaceHistory.visit('list', '/?chats=archived')
    threads.showArchived(true)
    return true
  },
  side: () => panels,
  viewAddress: (view, { traverse = true } = {}) => {
    const url = new URL(threadHref(threads.st.open.thread.id), 'http://placeholder')
    if (view) url.searchParams.set('view', view)
    else url.searchParams.delete('view')
    const entry = globalThis.history?.state
    if (!view && traverse && entry?.threadView) {
      workspaceHistory.go(-1, 'main')
    } else page.pushAddress({ threadView: Boolean(view) }, '', url.pathname + url.search)
  },
  address: (id) => {
    if (id) state.mainItem = { kind: 'thread', id }
    else if (state.mainItem?.kind === 'thread') state.mainItem = null
    const href = id ? threadHref(id) : '/'
    if (id) page.pushAddress(null, '', href)
    else { workspaceHistory.clear('main'); workspaceHistory.save(); schedule() }
  },
  enter: item => { if (item?.id === 'new-thread') workspaceHistory.front('main'); importRequest++; closeThread(); state.screen = 'threads'; state.mainItem = item; page.closeSheet(); schedule() },
  leave: goChats,
})
const apps = createApps({ registry, api, redraw: schedule, wide: () => state.wide,
  isCurrent: () => state.screen === 'apps', historyButton: () => backButton('main'),
  side: () => panels, navigate: item => panels.openMain(item),
  avatar: (id, { size = 40, font = 18 } = {}) => isOwner(id) ? blob({ initial: ownerInitial(), color: 'var(--latte-espresso)', ink: 'var(--latte-espresso-ink)', shape: '50%' }, { size, font }) : blob(agentLook(id, state.agents), { size, font }),
  agentName: id => isOwner(id) ? 'you' : state.agents.list.find(agent => agent.id === id)?.name ?? id ?? 'Unknown',
  newThread: () => buildAppThread(threads, state.agents.list), copy: copyText, leave: () => workspaceHistory.go(-1, 'main'),
})
function goApps({ link = false } = {}) {
  if (!link) return openPlace('apps')
  return panels.openMain({ kind: 'catalog', id: 'apps', fromOverlay: true, returnToList: !isWide() && workspaceHistory.state.front === 'list' })
}
function appsScreen({ list = false } = {}) {
  const embedded = !list && state.mainItem?.kind === 'app'
  return h('div', { class: 'screen apps-screen', key: 'screen:apps' }, apps.view({ embedded, empty: !embedded, url: embedded ? state.mainItem.url : null }), embedded ? null : page.nav())
}

let importRequest = 0
function openActivityThread(id) {
  return panels.openMain({ kind: 'thread', id })
}
async function openImportedSession(id) {
  if (!id) return
  const ticket = ++importRequest
  try {
    const body = await api('GET', `/threads/imported?session=${encodeURIComponent(id)}`)
    if (ticket !== importRequest) return
    const threadId = importedThreadId(body, id)
    if (!threadId) throw new Error('No imported thread was found for this chat.')
    await threads.open(threadId)
  } catch (error) {
    if (ticket !== importRequest) return
    goChats(); threads.st.error = error.message; schedule()
  }
}

function goChats() { return openPlace('chats') }

function goActivity() {
  if (state.sheet?.kind === 'activity') { page.closeSheet({ animate: true }); return }
  page.openSheet({ kind: 'activity' })
  activity.load()
}

function openPhoneActivity() { return goActivity() }

function activityScreen() {
  return h('section', { class: 'screen activity-screen', key: 'screen:activity', role: 'dialog', 'aria-label': 'Activity', 'aria-modal': 'true' }, activityPanel())
}

function activityPanel() {
  return h('div', { class: 'activity-panel' },
    !state.wide ? h('div', { class: 'activity-return' },
      h('button', { class: 'iconbtn ghost', 'aria-label': 'Close Activity', onclick: () => page.closeSheet() }, icon.close(18))) : null,
    activity.view())
}
const schedules = createSchedules({ api, redraw: schedule, openFile: ({ root, path }) => page.goFiles(root, path, { isFile: true }) })


async function loadHealth() {
  const health = await api('GET', '/health', undefined, { quiet: true }).catch(() => null)
  // Nothing of Listen or Brief is drawn unless the server says it can speak.
  if (sendKeys.value === null) sendKeys.refresh()
  registry.emit('health.changed', health)
  setAvatarColours(health?.avatar_colours)
  if (!health) {
    state.brokerDown = true
    errorTracker.resetReachability(false)
  } else if (!health.configured) {
    state.brokerDown = true
    state.brokerState = 'No broker is configured for this app (BROKER_URL is unset), so no session can be started.'
  } else if (!health.ok) {
    state.brokerDown = true
    state.brokerState = `The broker is not answering${health.status ? ` (${health.status})` : ''}. The page is up; the sessions are not.`
  } else {
    state.brokerDown = false
    state.brokerState = ''
    recordServerReachable()
  }
  schedule()
}

async function loadAttentionPersona() {
  try {
    const info = await api('GET', '/system/persona', undefined, { quiet: true })
    if (info && Object.hasOwn(info, 'persona')) {
      state.attentionPersona = info.persona || null
      schedule()
    }
  } catch { /* Older runtimes and minimal fixtures omit /system/persona; fallback picks starter/first agent. */ }
}

let availabilityReading = false
let nextAvailabilityRead = 0
async function loadAgentAvailability(force = false) {
  if (authExpired() || availabilityReading || (!force && Date.now() < nextAvailabilityRead)) return
  availabilityReading = true
  nextAvailabilityRead = Date.now() + 15000
  let notice = null
  try {
    const status = await api('GET', '/agent-availability', undefined, { quiet: true })
    if (status?.agents_can_run === false) notice = status
  } catch {
    // The thread's reconnect feedback already covers a host that can't answer.
  } finally {
    availabilityReading = false
  }
  if (JSON.stringify(notice) !== JSON.stringify(state.agentAvailability)) {
    state.agentAvailability = notice
    schedule()
  }
}

function runNotice() {
  const status = state.agentAvailability
  if (status?.agents_can_run !== false || !status.why?.[0]) return null
  const why = status.why[0], action = status.action
  const atProvider = action?.kind === 'provider' && state.sheet?.page === 'provider' && state.sheet.provider === action.provider
  const atConnections = action?.kind === 'providers' && state.sheet?.page === 'connections'
  const atAgents = action?.kind === 'agents' && state.sheet?.page === 'agents' && !state.sheet.detail && !state.sheet.archivedAgents
  const atArchive = action?.kind === 'archived' && state.sheet?.archivedAgents
  const act = action && !atProvider && !atConnections && !atAgents && !atArchive
  return h('div', { class: 'loginwarn run-notice', key: 'agent-availability', role: 'status' },
    h('span', { text: `Agents can’t run: ${act && action.label === why ? '' : why}` }),
    act ? h('button', { class: 'loginwarn-act', type: 'button', text: action.label, onclick: () => {
      if (state.editor) page.closeEditor()
      if (action.kind === 'provider') {
        page.goSettings('provider', action.provider)
        loadProviders()
      } else if (action.kind === 'providers') {
        page.goSettings('providers')
        loadProviders()
      } else {
        page.goSettings('agents')
        if (action.kind === 'archived') {
          state.sheet.archivedAgents = true
          settingsProfiles.archived()
        }
      }
    } }) : null)
}

function loadAgents() {
  if (agentsRequest) return agentsRequest
  const revision = agentRosterRevision
  agentsRequest = api('GET', '/agents').then(body => {
    // A profile change made here wins over a read started before it.
    if (revision !== agentRosterRevision || !Array.isArray(body?.agents)) return
    recordFaceSlots(body.agents)
    const current = createAgents(body.agents)
    const hadRoster = state.agentsReady
    if (hadRoster && JSON.stringify(current.list) === JSON.stringify(state.agents.list)) return
    state.agents = current
    state.agentsReady = true
    if (hadRoster) {
      threads.refreshAgents()
      sidePanel.threads.refreshAgents()
    } else schedule()
  }).catch(() => {
    // A failed read does not tell us that an agent has gone.
  }).finally(() => { agentsRequest = null })
  return agentsRequest
}

// Every provider the host knows, wired or not. A row saying "Codex — not
// wired" is an answer; a missing row is a bug report. The sentence in `reason`
// is the host's and is shown as given.
async function loadProviders() {
  try {
    const body = await api('GET', '/providers')
    state.providers = Array.isArray(body?.providers) ? body.providers : []
    state.providersError = ''
  } catch (error) {
    state.providersError = error.message
    state.providers = []
  }
  loadAgentAvailability(true)
  schedule()
}

// The one number the page has to know before it does something the host would
// refuse. The web relay passes through the broker's limits. Video waits for
// the answer before sending its bytes.
let limitsRequest
function loadLimits() {
  return limitsRequest ??= api('GET', '/limits').catch(() => null).then(limits => {
    const cap = limits?.attachment_max_bytes, videoCap = limits?.video_attachment_max_bytes
    const rMax = limits?.resumable_upload_max_bytes, rChunk = limits?.resumable_upload_chunk_bytes
    const rAvail = limits?.resumable_upload_available_bytes, largeThr = limits?.large_file_threshold_bytes
    state.maxAttachmentBytes = Number.isFinite(cap) ? cap : null
    state.maxVideoBytes = Number.isFinite(videoCap) ? videoCap : null
    state.resumableMaxBytes = Number.isFinite(rMax) && rMax > 0 ? rMax : null
    state.resumableChunkBytes = Number.isFinite(rChunk) && rChunk > 0 ? rChunk : null
    state.resumableAvailableBytes = Number.isFinite(rAvail) && rAvail >= 0 ? rAvail : null
    state.largeFileThresholdBytes = Number.isFinite(largeThr) && largeThr > 0 ? largeThr : null
    page.files.setUploadLimits(limits)
    schedule()
  }).finally(() => { limitsRequest = null })
}


// ---------------------------------------------------------------- navigating

function goHome() {
  if (state.mainItem?.kind === 'profile') {
    workspaceHistory.clear('main'); mainPanel.clear()
  }
  openPlace('chats')
}

function goProfile(agent, { push = true, routed = false } = {}) {
  if (push && !routed) return panels.openMain({ kind: 'profile', id: agent })
  importRequest++
  files.closeFile()
  threads.close({ navigate: false })
  closeThread()
  state.screen = 'profile'
  state.mainItem = { kind: 'profile', id: agent }
  state.profileAgent = agent
  state.profileTab = 'activity'
  profileActivity.st.kind = ''; profileActivity.st.project = ''
  profileActivity.filter('agent', agent)
  profiles.load('agent', agent, { tab: push ? undefined : restoredProfileTab(agent) })
  schedules.load(agent)
  schedule()
}

function closeThread() {
  registry.emit('field.reset', { host: page }); state.editor = false;
  page.closeMenus(); clearAttachments(state.attach); page.draft.value = ''; page.growDraft()
}

// The composer's contents, under the id of the chat they were written in. The
// files are the ones the host has already written down: a path is the whole of
// what this browser holds of a file, and a chip for an upload that was still
// going when the chat was left would be a chip about nothing.
function saveDraft() { if (page.activeThread()) threads.saveCompose() }


// -------------------------------------------------------------- attachments

// A file or an image, from the phone's own chooser to the host's disk.
//
// Three things about this are deliberate. The browser's chooser is the only
// picker — "Pick from Files" is the app's own vault and Files is out of scope,
// so that row is on the sheet and disabled rather than missing. The cap is
// answered before a byte moves, because a phone on a slow connection should be
// told in the composer and not after a minute. And the bytes go through this
// app's `/api` for the same reason everything else does: the broker's token is
// in the container and never in the page.
function chooseFiles(input) {
  page.closeMenus()
  // A chooser that answers with the same file twice must fire twice, and an
  // `input` whose value still holds that file does not.
  input.value = ''
  input.click()
}

function picked(input) {
  const files = [...(input.files ?? [])]
  input.value = ''
  intake(files.map((file) => ({ file, name: file.name })))
}

// Every file this app takes in, however it arrived: the chooser above, a
// screenshot pasted into the field, a drag dropped on the chat. One path, so a
// pasted image is refused for the same reason and with the same sentence as a
// chosen one, and shows the same chip while it goes.
//
// **A draft holds its files rather than sending them**, because the attachments
// route is a session's and a draft has no session. The chip is the same chip and
// the cap is checked in the same place; what is different is only when the bytes
// move, which is the moment the first message creates the chat. See
// The thread owns the upload.
//
// It answers the uploads it started, so a caller that has to wait for them —
// there is exactly one, and it is that first message — can.
function intake(entries) {
  return intakeFor(page, entries)
}

function intakeFor(owner, entries) {
  const thread = owner.activeThread()
  if (!thread || thread.creating) return []
  const going = entries.map(({ file, name }) => uploadFile(owner, thread, file, name))
  schedule()
  return going
}

// ------------------------------------------------------------ drag and drop
//
// A file dragged onto a chat is a file attached to the message being written,
// which is what every other chat application on the machine does and what the
// browser will otherwise answer by *navigating to the file* — a dropped image
// replaces the page with the image, and the draft, the chips and the open
// stream go with it. So the document refuses the default everywhere (`swallow`
// at the foot of this file) and the chat takes it.
//
// Two facts about `dragover` shape this. It fires continuously while the
// pointer moves, so the highlight is set once and redrawn only on the change;
// and its `preventDefault` is what tells the browser a drop is allowed here at
// all — without it the drop event never comes.
function dragProps() {
  return {
    ondragover: (event) => {
      if (!carriesFiles(event.dataTransfer)) return
      event.preventDefault?.()
      if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy'
      if (state.dragging) return
      state.dragging = true
      schedule()
    },
    // A pointer leaving for a node inside this one has not left: a drag across
    // the composer crosses a dozen elements and a highlight that flickered on
    // each of them would be the page arguing with itself.
    ondragleave: (event) => {
      if (!state.dragging) return
      const to = event.relatedTarget ?? null
      if (to && event.currentTarget?.contains?.(to)) return
      state.dragging = false
      schedule()
    },
    ondrop: (event) => {
      event.preventDefault?.()
      state.dragging = false
      intake(filesFrom(event.dataTransfer))
      schedule()
    },
  }
}


function attachStoredFile(owner, attachment) {
  const thread = owner.activeThread()
  if (!thread || thread.creating || !attachment?.path) return
  const attachmentState = owner.state.attach
  const item = addFile(attachmentState, { name: attachment.name, size: attachment.size, type: attachment.type ?? '' }, { name: attachment.name })
  if (attachment.large || attachment.root === 'large') item.resumable = true
  markStored(attachmentState, item, { attachments: [attachment] })
  owner.saveDraft()
  schedule()
}

function hasActiveResumableUploads() {
  const inAttach = (attach) => (attach?.items ?? []).some(i => i.resumable && !i.path && !i.error && !i.interrupted)
  if (inAttach(state.attach) || inAttach(sidePanel?.state?.attach)) return true
  if (page.files?.hasActiveUploads?.() || sidePanel?.files?.hasActiveUploads?.()) return true
  return false
}

async function reconcileComposerUploads(owner) {
  const thread = owner.activeThread()
  if (!thread || thread.creating) return
  const tid = thread.thread.id
  const { active, completed } = await reconcileUploads()
  if (owner.activeThread() !== thread) return
  let changed = false
  for (const done of completed) {
    if (done.target !== 'attachment' || done.threadId !== tid || !done.result?.path) continue
    if (owner.state.attach.items.some(i => i.path === done.result.path)) continue
    const item = addFile(owner.state.attach, { name: done.result.name, size: done.result.size, type: done.result.type ?? '' }, { name: done.result.name })
    item.resumable = true
    markStored(owner.state.attach, item, { attachments: [done.result] })
    if (done.result.root === 'large') page.files.loadRoots()
    changed = true
  }
  for (const rec of active) {
    if (rec.target !== 'attachment' || rec.threadId !== tid) continue
    if (addInterruptedUpload(owner.state.attach, rec)) changed = true
  }
  if (changed) {
    owner.saveDraft()
    schedule()
  }
}

function resumePickedAttachment(owner, item, file) {
  const thread = owner.activeThread()
  if (!thread || !item || !file) return
  if (Number.isFinite(item.size) && file.size !== item.size) {
    item.statusNote = `Please select ${item.name} (${bytes(item.size)}) to resume.`
    item.error = `That file is ${file.name} (${bytes(file.size)}). Pick ${item.name} (${bytes(item.size)}) to resume where you left off.`
    schedule()
    return
  }
  item.error = null
  item.interrupted = false
  item.status = 'uploading'
  item.statusNote = ''
  schedule()
  uploadFile(owner, thread, file, item.name, { resumeItem: item })
}

function cancelInterruptedAttachment(owner, item) {
  if (!item) return
  if (item.uploadId) cancelServerUpload(item.uploadId)
  removeAttachment(owner.state.attach, item.id)
}

async function uploadFile(owner, thread, file, name, { resumeItem = null } = {}) {
  const attachmentState = owner.state.attach
  const item = resumeItem ?? addFile(attachmentState, file, { name })
  const controller = item.controller = new AbortController()
  const { signal } = controller
  const video = isVideoName(item.name)
  const attachmentsPath = `/api/threads/${encodeURIComponent(thread.thread.id)}/attachments`
  try {
    const needsLimits = !owner.threads.st.fixture && (
      (video && !state.maxVideoBytes)
      || (!state.maxAttachmentBytes)
      || (Number.isFinite(file?.size) && file.size > (state.maxAttachmentBytes || 10 * 1024 * 1024) && !state.resumableMaxBytes)
    )
    if (needsLimits) await loadLimits()
    if (signal.aborted) return
    const complaint = tooBig(file, state.maxAttachmentBytes, state.maxVideoBytes, item.name, state.resumableMaxBytes)
    if (complaint) throw new Error(complaint)
    if (video && !state.maxAttachmentBytes && !state.resumableMaxBytes && !owner.threads.st.fixture) {
      throw new Error('Couldn’t check the video size limit. Try attaching it again in a moment.')
    }
    const singleShotCap = state.maxAttachmentBytes || 10 * 1024 * 1024
    const useResumable = !owner.threads.st.fixture
      && Boolean(state.resumableMaxBytes)
      && (Boolean(resumeItem) || (Number.isFinite(file?.size) && file.size > singleShotCap))

    const progress = (loaded, total) => { markProgress(attachmentState, item, loaded, total); schedule() }
    let answer
    if (owner.threads.st.fixture) {
      answer = await owner.threads.uploadPreview(file, item.name)
    } else if (useResumable) {
      item.resumable = true
      item.status = 'uploading'
      item.loaded = resumeItem?.loaded ?? 0
      item.rate = 0
      item.eta = null
      item.statusNote = ''
      schedule()
      const handle = startResumableUpload({
        file,
        name: item.name,
        target: 'attachment',
        threadId: thread.thread.id,
        resumeId: resumeItem?.uploadId ?? null,
        chunkBytes: state.resumableChunkBytes ?? undefined,
        onProgress: (p) => {
          if (signal.aborted) return
          if (p.id) item.uploadId = p.id
          item.loaded = Number.isFinite(p.loaded) ? p.loaded : item.loaded
          item.rate = p.rate ?? 0
          item.eta = p.eta ?? null
          item.status = p.status ?? 'uploading'
          item.statusNote = p.message || ''
          item.destRoot = p.destRoot ?? item.destRoot
          markProgress(attachmentState, item, item.loaded, item.size)
          schedule()
        },
      })
      item.uploadHandle = handle
      signal.addEventListener('abort', () => handle.cancel(), { once: true })
      const finished = await handle.promise
      item.uploadHandle = null
      if (!signal.aborted && finished?.result) {
        answer = { attachments: [finished.result] }
        if (finished.result.root === 'large') page.files.loadRoots()
      }
    } else if (video && state.maxVideoBytes) {
      answer = await put(`${attachmentsPath}?${new URLSearchParams({ name: item.name })}`, file, progress, { method: 'PUT', signal })
    } else {
      const form = new FormData()
      form.append('file', file, item.name)
      answer = await put(attachmentsPath, form, progress, { signal })
    }
    if (!signal.aborted && answer) markStored(attachmentState, item, answer)
  } catch (err) {
    if (!signal.aborted && !err?.aborted) {
      markFailed(attachmentState, item, [404, 405].includes(err.status) ? 'Attachments aren’t available on this runtime yet.' : err.message)
    }
  } finally {
    item.controller = null
    item.uploadHandle = null
    if (!signal.aborted && owner.activeThread() === thread) owner.saveDraft()
    schedule()
  }
}

// The bytes on the wire, with progress where the browser can report it.
//
// `fetch` cannot say how far an upload has got — there is no progress event on
// a request body — so this is the one place in the app that uses
// `XMLHttpRequest`, and it falls back to `fetch` where there is none. A browser
// without it gets a pending chip instead of a moving one, which is honest: the
// page says a file is going up and does not invent how far.
function put(url, body, onProgress, { signal, method = 'POST' } = {}) {
  const XHR = globalThis.XMLHttpRequest
  if (!XHR) {
    return fetch(url, { method, body, signal }).then(async (res) => {
      const parsed = await res.json().catch(() => null)
      if (!res.ok) throw Object.assign(new Error(sentenceOf(parsed) ?? `the upload was refused (${res.status})`), { status: res.status })
      return parsed
    })
  }
  return new Promise((resolve, reject) => {
    const xhr = new XHR()
    xhr.open(method, url)
    const abort = () => xhr.abort()
    signal?.addEventListener('abort', abort, { once: true })
    xhr.addEventListener('loadend', () => signal?.removeEventListener('abort', abort), { once: true })
    xhr.upload?.addEventListener('progress', (event) => {
      if (event.lengthComputable) onProgress(event.loaded, event.total)
    })
    xhr.addEventListener('load', () => {
      if (xhr.status === 401 || (xhr.responseURL && new URL(xhr.responseURL, location.href).pathname !== new URL(url, location.href).pathname)) { expireAuth(); reject(Object.assign(new Error('Sign in again'), { status: 401 })); return }
      let parsed = null
      try {
        parsed = JSON.parse(xhr.responseText || 'null')
      } catch {
        parsed = null
      }
      if (xhr.status < 200 || xhr.status >= 300) {
        reject(Object.assign(new Error(sentenceOf(parsed) ?? `the upload was refused (${xhr.status})`), { status: xhr.status }))
        return
      }
      resolve(parsed)
    })
    xhr.addEventListener('error', () => reject(new Error('The upload lost its connection. Try attaching the file again.')))
    xhr.addEventListener('abort', () => reject(new Error('The upload was stopped.')))
    xhr.send(body)
  })
}

document.addEventListener('click', usedControl, true)
const onboarding = { checking: true, needed: false, hello: null }
async function continueWelcome() {
  if (!state.providers.some(p => ['claude-code', 'codex', 'antigravity', 'opencode'].includes(p.id) && p.connected)) return
  page.providerSignIn.cancel()
  onboarding.needed = false
  if (isWide() || !onboarding.listOnPhone) await threads.open(onboarding.hello)
  schedule()
}
function render() {
  beginErrorRenderPass()
  registry.emit('rendering', {})
  const wasWide = state.wide
  state.wide = isWide()
  if (wasWide !== state.wide) appHostBridge?.sync()
  appModalHistory.sync()
  panels.sync()
  state.collapsed = store.sidebarHidden || panels.tucked()
  panels.restore()
  if (!panels.visible() && ['draft', 'editor', 'file'].some(target => sidePanel.host.fieldActivity(target))) registry.emit('field.reset', { host: sidePanel.host })
  if (state.screen.startsWith('plugin:') && !registry.entries('rail.section').some(entry => entry.id === state.screen.slice(7))) goChats()
  const modern = state.screen === 'threads' || state.screen === 'home'
  const currentSection = state.wide ? state.navigator : state.screen
  if (previousSection !== currentSection) { registry.emit('section.changed', { from: previousSection, section: currentSection }); previousSection = currentSection }
  const section = registry.entries('rail.section').find(entry => !entry.component &&
    (state.screen.startsWith('plugin:') ? entry.id === state.screen.slice(7) : entry.screens?.includes(state.screen)))
  // Register visible side speech rows before the main surface asks for the one
  // floating player, so it never duplicates controls already beside it.
  const beside = panels.visible() ? sidePanel.view() : null
  const content = !state.wide && section ? registry.invoke(section, 'render', { wide: false, screen: state.screen }) : null
  const welcoming = onboarding.checking || onboarding.needed
  let screen = authExpired() ? signInAgain()
    : welcoming ? welcomeScreen({ checking: onboarding.checking, providers: state.providers, signIn: page.providerSignIn, continueWith: continueWelcome, retry: loadProviders, error: state.providersError })
    : state.wide ? page.desk(beside) : section?.frame === 'full' ? content : h('div', { class: 'screen plugin-screen' },
      state.mainItem?.kind === 'directory' ? null : backButton('main'), state.screen === 'item' ? renderPanel({ host: page, item: state.mainItem }) : content, state.mainItem ? null : page.nav())
  if (!state.wide && state.mainItem && !welcoming && !authExpired()) {
    const browsing = workspaceHistory.state.front === 'list'
    const section = registry.entries('rail.section').find(entry => entry.id === state.navigator && !entry.component)
    let list = null
    if (browsing) {
      if (state.navigator === 'files') list = page.filesScreen({ list: true })
      else if (state.navigator === 'chats') list = h('div', { class: 'tt-shell' }, threads.list(false), page.nav())
      else if (state.navigator === 'apps') list = appsScreen({ list: true })
      else list = h('div', { class: 'screen plugin-screen' }, section && registry.invoke(section, 'render', { wide: false }), page.nav())
    }
    screen = h('div', { class: 'phone-workspace', key: 'phone-workspace' },
      h('div', { class: 'phone-panel', key: 'phone-panel', 'data-panel': 'main', hidden: browsing, inert: browsing }, screen),
      list ? h('div', { class: 'phone-list', key: 'phone-list' }, list) : null)
  }
  const notice = state.editor || state.sheet?.kind === 'settings' ? null : runNotice()
  if (!state.wide && state.sheet?.kind === 'activity') screen.setAttribute('inert', '')
  const deletion = deletedFileNotice
  const deleted = deletion ? h('div', { class: `listnotice fs-delete-toast${deletion.isError ? ' has-error' : ''}`, key: 'file-deleted' },
    h('span', { class: 'listnotice-text', role: deletion.isError ? 'alert' : 'status', 'data-error-handoff': deletion.isError ? 'own' : null, text: deletion.text }),
    deletion.restoreId ? h('button', { class: 'listnotice-act', type: 'button', text: 'Undo', disabled: deletion.busy, onclick: () => undoFileDeletion(deletion) }) : null,
    deletion.isError ? askAgentButton({ message: deletion.text, surface: 'files-restore-toast', page: 'Files', variant: 'toast', compact: true, inThread: false, onSent: () => { deletedFileNotice = null; clearTimeout(deletedFileNoticeTimer) } }) : null) : null
  morph(root, authExpired() || welcoming ? [screen] : [notice, screen, deleted, ...registry.draw('app.overlay', { slot: 'overlay', screen: state.screen, wide: state.wide })])
  endErrorRenderPass()
  page.fitToolOutputs(); if (modern || state.wide && state.navigator === 'chats') threads.afterRender()
  if (panels.visible()) sidePanel.afterRender()
  page.restoreFilePlace(); if (panels.visible()) sidePanel.host.restoreFilePlace()
  activity.syncDialog(); profileActivity.syncDialog(); engineerActivity.syncDialog(); profileUI.syncFocus(); settingsProfileUI.syncFocus()
  running.syncDialog(); fitPreviewTables(root); page.fitMine(); landOnFragment(); menuSurfaces.sync(); for (const ctrl of filesControllers()) ctrl.focusRename(); files.revealOpen(root); revealThemeChoice(); notifications.syncPresence(activeVisibleThreads()); registry.emit('rendered', { root, screen: state.screen })
}


// A link to a heading opens its file and then lands on the heading, once,
// when the preview that holds it has been drawn.
function revealThemeChoice() {
  const picker = root.querySelector?.('.theme-picker'), chosen = picker?.querySelector('.theme-choice.on')
  const selection = `${theme.value.theme}:${picker?.clientWidth}`
  if (!chosen?.getBoundingClientRect || picker.__chosenTheme === selection) return
  const card = chosen.getBoundingClientRect(), strip = picker.getBoundingClientRect()
  if (!strip.width) return
  picker.__chosenTheme = selection
  if (card.left < strip.left) picker.scrollLeft += layoutPixels(card.left - strip.left)
  else if (card.right > strip.right) picker.scrollLeft += layoutPixels(card.right - strip.right)
}

function landOnFragment() {
  const f = page.files.st.file
  if (!f?.fragment || f.loading || f.mode !== 'preview') return
  const want = anchorOf(f.fragment.replace(/^\^/, ''))
  const heading = [...(root.querySelectorAll?.('.anchored') ?? [])].find((n) => n.getAttribute('data-anchor') === want && (n.closest?.('[data-panel]')?.getAttribute('data-panel') ?? 'main') === 'main')
  f.fragment = null
  heading?.scrollIntoView?.({ block: 'start' })
  f.landed = heading ? want : null
}


// ------------------------------------------------- the keyboard, and the box
//
// The app is sized to the **visual** viewport rather than left at the
// stylesheet's `100dvh`, because a phone's keyboard does not shorten the page:
// it slides over the bottom of it. Laid out to the window's height, the
// composer ends up in the part of the app the keyboard is covering — the send
// button half off the screen and nothing under it, which is what the owner saw.
//
// `viewport.js` is the arithmetic and is a pure function of the numbers below;
// this is the six lines that read them and write the result onto `#app`. The
// transcript is kept at its end across the change when the reader was already
// there, which is the same rule a delta follows.
const visual = globalThis.visualViewport ?? null
let frame = null

function viewportNumbers() {
  return {
    innerHeight: globalThis.innerHeight ?? 0,
    height: visual?.height ?? null,
    offsetTop: visual?.offsetTop ?? 0,
    scale: visual?.scale ?? 1,
  }
}

function fitViewport() {
  const next = appFrame(viewportNumbers())
  if (sameFrame(frame, next)) return
  frame = next
  // A browser with no visual viewport and no `innerHeight` to read is left
  // with the stylesheet's own height rather than being given a zero.
  if (next.height === 0) return
  root.style.height = `calc(${next.height}px / var(--ui-scale, 1))`
  // The browser may scroll the visual viewport down over the layout one to
  // lift the focused field clear of the keyboard; the app goes with it.
  root.style.transform = next.offset === 0 ? '' : `translateY(calc(${next.offset}px / var(--ui-scale, 1)))`
  // For the stylesheet, which uses it for nothing yet and is the honest place
  // to say a keyboard is up if it ever needs to.
  root.dataset.keyboard = next.keyboard > 0 ? 'open' : 'closed'
}


function pushAddress(data, title, href, repeat = false) {
  appModalHistory.leave()
  const url = modalURL(new URL(href, globalThis.location?.href ?? 'http://placeholder'), null)
  url.searchParams.delete('side')
  workspaceHistory.visit('main', url.pathname + url.search + url.hash, data ?? {}, repeat)
}

function openPlace(id) {
  if (state.sheet) page.closeSheet()
  if (isWide()) page.setCollapsed(false)
  workspaceHistory.select(id)
  showList()
  return true
}

function browseFiles(root, path, { push = true, hidden = false } = {}) {
  if (state.navigator !== 'files') openPlace('files')
  if (state.wide && state.collapsed) page.setCollapsed(false)
  const href = filesHref(root, path)
  if (push) appModalHistory.leave()
  if (push && href !== (workspaceHistory.current('list')?.href ?? '/files')) workspaceHistory.visit('list', href)
  else if (push) workspaceHistory.front('list')
  page.files.show(root, path, { isFile: false, keepFile: true })
  if (hidden) page.files.st.notice = FILES_LOCATION_HIDDEN
  if (!state.mainItem) state.screen = 'files'
  schedule()
}

function showList({ focus = true } = {}) {
  const id = workspaceHistory.state.tab
  state.navigator = id
  const url = new URL(workspaceHistory.current('list')?.href ?? placeHref(id), 'http://placeholder')
  if (id === 'files') {
    const at = parseFilesPath(url.pathname)
    page.files.show(at?.root, at?.path, { isFile: false, keepFile: true })
    if (workspaceHistory.state.hiddenLocation) { page.files.st.notice = FILES_LOCATION_HIDDEN; delete workspaceHistory.state.hiddenLocation }
  } else if (id === 'chats') threads.showArchived(url.searchParams.get('chats') === 'archived', { focus })
  if (!state.mainItem) state.screen = listScreen(id)
  const section = registry.entries('rail.section').find(entry => entry.id === id && !entry.component)
  if (section?.load) registry.invoke(section, 'load', { host: page })
  schedule()
}
function listScreen(id) {
  return id === 'chats' ? 'home' : ['apps', 'files'].includes(id) ? id : `plugin:${id}`
}

function overlayBack() {
  if (document.documentElement.classList?.contains('visual-view-open')) return closeVisualView
  if (document.documentElement.classList?.contains('image-view-open')) return closeImageView
  const dialog = document.querySelector?.('dialog[open]')
  if (dialog) return () => {
    if (dialog.requestClose) dialog.requestClose()
    else if (dialog.dispatchEvent(new Event('cancel', { cancelable: true }))) dialog.close?.()
  }
  if (menuSurfaces.active()) return menuSurfaces.back
  if (state.sheet?.kind === 'market') return modules.market.backMarketOverlay
  if (state.sheet) return () => page.closeSheet()
  const host = panels.focused() === 'side' ? sidePanel.host : page
  if (host.state.editor) return host.closeEditor
  return null
}

const workspaceHistory = createWorkspaceHistory({
  address: workspace => {
    const main = workspaceHistory.current('main'), list = workspaceHistory.current('list')
    const visible = isWide() || workspace.front === 'main' ? main : null
    return withSide(visible?.href ?? list?.href ?? placeHref(workspace.tab), sideItem())
  },
  apply: restoreSurface,
  guard: (surface, retry) => surface === 'list' || (surface === 'side' ? sidePanel : mainPanel).guard(retry),
  overlay: overlayBack,
  restoreModal: modal => appModalHistory.restore(modal),
})
const appModalHistory = createAppModalHistory({ navigation: workspaceHistory, sheet: () => state.sheet, restore: sheet => {
    if (sheet.kind === 'market') { modules.market.openMarket({ kind: sheet.k, q: sheet.q, id: sheet.id }); if (sheet.install) modules.market.openLinkInstall({ link: sheet.install }); return }
    page.openSheet(sheet, { restoring: true })
    if (sheet.kind === 'activity') activity.load()
    if (sheet.detail) modules.settings.goSettingsDetail(sheet.detail.kind, sheet.detail.id, { tab: restoredProfileTab(sheet.detail.id), fromReviewerPlugin: sheet.fromReviewerPlugin })
    if (sheet.archivedAgents) settingsProfiles.archived()
    if (sheet.kind === 'settings' && sheet.page === 'plugins') {
      if (pluginSettingsUI.st.selected?.id === sheet.provider) pluginSettingsUI.opened()
      else modules.settings.syncSettingsPlugin(sheet.provider)
    }
  } })
modules.files = mountFiles(page)
modules.accounts = mountAccounts(page)
modules.composer = mountComposer(page)
modules.transcript = mountTranscript(page)
modules.settings = mountSettings(page)
modules.layout = mountLayout(page)
modules.sheets = mountSheets(page)
modules.market = mountMarket(page)
const sidePanel = mountSidePanel(page, activityOptions)
const mainPanel = {
  threads,
  pending: () => Boolean(threads.st.open?.creating || threads.st.open?.createFailed),
  item: () => state.mainItem?.kind === 'file' && files.st.file ? { ...state.mainItem, mode: files.st.file.mode }
    : state.mainItem?.kind === 'app' && apps.st.selected ? { kind: 'app', app: apps.st.selected, url: state.mainItem.url }
    : state.mainItem?.kind === 'thread' ? { ...state.mainItem, view: threads.currentView() } : state.mainItem,
  guard: retry => {
    if (!files.dirty()) return true
    files.guard(null); files.st.sheet.proceed = page.proceedThen(retry); return false
  },
  transfer: (to, id) => threads.transferTo(to.threads, id),
  clear: () => { state.mainItem = null; threads.close({ navigate: false }); files.closeFile(); apps.st.selected = null; closeThread(); if (state.screen !== 'apps') state.screen = 'home' },
  open: item => {
    if (item.push !== false) recordMain(item)
    if (item.kind === 'thread') {
      files.closeFile(); apps.st.selected = null
      const pending = threads.open(item.id, { routed: true, push: false, listing: item.listing, message: item.message, focusMessage: item.focusMessage })
      if (item.view) threads.setView(item.view)
      return pending
    }
    if (item.kind === 'file') return page.goFiles(item.root, item.path, { isFile: true, row: item.row, fragment: item.fragment, mode: item.mode, routed: true, push: item.push !== false, list: item.list, returnThread: item.returnThread })
    if (item.kind === 'profile') return goProfile(item.id, { push: item.push !== false, routed: true })
    const ticket = ++importRequest
    threads.close({ navigate: false }); files.closeFile(); closeThread(); page.closeSheet()
    state.mainItem = itemDescriptor(item)
    state.screen = item.kind === 'app' ? 'apps' : 'item'
    if (item.kind === 'catalog') apps.load()
    if (item.kind !== 'app') { schedule(); return }
    const url = appURL(item.url ?? item.app?.url)
    apps.st.selected = null; apps.st.frameError = ''
    if (item.app && item.app.kind !== 'plugin') { apps.open(item.app, null, { routed: true, recordOpen: Boolean(item.recordOpen) }); return }
    apps.load().then(() => {
      if (state.mainItem?.kind !== 'app' || importRequest !== ticket || apps.st.error) return
      const app = findAppByURL(apps.st.apps, url)
      if (app && canFrame(app)) apps.open(app, null, { routed: true, recordOpen: Boolean(item.recordOpen) })
      else { apps.st.frameError = app ? 'This app opens in a browser.' : missingAppMessage(url); schedule() }
    })
  },
}

function recordMain(item) {
  const url = new URL(itemHref(item), 'http://placeholder')
  if (item.list) url.searchParams.set('list', item.list)
  if (item.view) url.searchParams.set('view', item.view)
  if (item.message) url.searchParams.set('message', item.message)
  if (item.fragment) url.hash = item.fragment
  pushAddress({ item: itemDescriptor(item), returnToList: item.returnToList, returnModal: item.returnModal, returnThread: item.returnThread, threadView: Boolean(item.view) }, '', url, item.fromOverlay)
}
function sideItem() {
  return workspaceHistory.current('side')?.data.item ?? null
}
function recordSide(value) {
  const item = itemDescriptor(value)
  if (!item) {
    if (sideItem()) { workspaceHistory.clear('side'); workspaceHistory.save() }
    return
  }
  const view = value.view || null
  const href = itemHref(item) + (view ? '?view=' + encodeURIComponent(view) : '')
  if (workspaceHistory.current('side')?.href !== href) workspaceHistory.visit('side', href, { item: { ...item, view } })
}
function recoverMissingThread(id) {
  if (workspaceHistory.current('main')?.href && threadFromPath(new URL(workspaceHistory.current('main').href, 'http://placeholder').pathname) !== id) return
  workspaceHistory.forget(step => step.surface === 'main' && threadFromPath(new URL(step.href, 'http://placeholder').pathname) === id)
  mainPanel.clear(); workspaceHistory.save(); restoreSurface('main')
  appModalHistory.sync()
}

const filesControllers = () => page.panelHosts().flatMap(host => host.filesControllers())
function hasFileDraft(resource) {
  return filesControllers().some(files => sameFileAddress(files.st.file, resource) && files.dirty())
}

let fileDeleteInFlight = false
let deletedFileNotice = null, deletedFileNoticeTimer
function showFileDeletionNotice(notice) {
  deletedFileNotice = notice
  clearTimeout(deletedFileNoticeTimer)
  deletedFileNoticeTimer = setTimeout(() => { deletedFileNotice = null; schedule() }, notice?.isError ? 10000 : 5000)
  schedule()
}

async function undoFileDeletion(notice) {
  if (notice !== deletedFileNotice || notice.busy) return
  notice.busy = true
  clearTimeout(deletedFileNoticeTimer)
  schedule()
  const { resource, restoreId, name } = notice
  try {
    const result = await api('POST', '/files/restore', { root: resource.root, restore_id: restoreId })
    if (result?.ok !== true) throw new Error('The server did not confirm the restore.')
    for (const files of filesControllers()) files.refreshContainingFolder(resource)
    if (notice === deletedFileNotice) showFileDeletionNotice({ text: `Restored ${name}.` })
  } catch (error) {
    if (notice === deletedFileNotice) showFileDeletionNotice({ ...notice, text: error.message, isError: true, busy: false })
  }
}

async function deleteWorkspaceFile(resource) {
  if (fileDeleteInFlight) throw new Error('A file is already being deleted. Try again in a moment.')
  fileDeleteInFlight = true
  const controllers = filesControllers()
  let finish
  const flight = new Promise(resolve => { finish = resolve })
  const holds = controllers.map(files => files.holdSavesForDelete(resource, flight)).filter(Boolean)
  try {
    await Promise.all(holds.map(hold => hold.ready))
    const { root, path } = resource
    const result = await api('POST', '/files/delete', { root, path })
    if (result?.ok !== true) throw new Error('The server did not confirm the deletion.')

    const offered = controllers.flatMap(files => files.st.roots.shortcuts)
    if (fileShortcuts(store.files, offered).some(shortcut => sameFileAddress(shortcut, resource))) {
      store.files = toggleFileShortcut(store.files, offered, root, path, 'file')
    }
    for (const files of controllers) files.removeDeletedFile(resource)
    recoverDeletedFile(resource)
    const name = resource.name ?? fileNameOf(path)
    showFileDeletionNotice({ text: `Deleted ${name}.`, name, resource, restoreId: result.restore_id })
  } finally {
    for (const hold of holds) hold.release()
    finish()
    fileDeleteInFlight = false
  }
}

function recoverDeletedFile(resource) {
  const matches = step => {
    if (!step || step.surface === 'list') return false
    const item = step.data.item ?? itemFromURL(step.href)
    return item?.kind === 'file' && sameFileAddress(item, resource)
  }
  const main = workspaceHistory.current('main'), side = workspaceHistory.current('side')
  const restoreMain = matches(main), restoreSide = matches(side)
  workspaceHistory.forget(matches)
  if (restoreMain && main.data.returnToList) workspaceHistory.state.front = 'list'
  workspaceHistory.save()
  if (restoreMain) restoreSurface('main')
  if (restoreSide) {
    sidePanel.clear()
    restoreSurface('side')
  }
  appModalHistory.sync()
}
function restoredProfileTab(id) {
  const profile = globalThis.history?.state?.profileReturn
  return profile?.id === id ? profile.tab : undefined
}
const savedLayout = readPanels()
const panels = createPanels({ initialSide: globalThis.location?.href ? null : savedLayout.side, main: mainPanel, side: sidePanel, changed: schedule, address: recordSide,
  beforeOpen: () => {
    if (!state.sheet) return
    const returnToList = !isWide() && workspaceHistory.state.front === 'list'
    page.closeSheet()
    return { fromOverlay: true, returnToList }
  },
  revealMain: item => {
    if (item.push === false) return
    if (item.fromOverlay) recordMain(item)
    else workspaceHistory.front('main')
  },
})
function backAction(surface, label) {
  return workspaceHistory.can(-1, surface) ? { title: label ?? backTitle(), label, shortcut: true, go: () => workspaceHistory.go(-1, surface) } : null
}
function backButton(surface, label) { return historyBackButton(backAction(surface, label)) }

function restoreSurface(surface) {
  if (surface === 'list') return showList()
  if (surface === 'side') {
    const next = sideItem()
    if (next && panels.available()) panels.openSide(next)
    else if (next) { panels.st.side = next; panels.st.loaded = false }
    else panels.close()
    return
  }
  const visit = workspaceHistory.current('main')
  if (!visit) { mainPanel.clear(); showList(); return }
  const url = new URL(visit.href, 'http://placeholder'), item = visit.data.item ?? itemFromURL(url)
  if (!item) return
  let fragment = url.hash.slice(1) || null
  if (fragment) { try { fragment = decodeURIComponent(fragment) } catch { /* literal legacy fragment */ } }
  panels.openMain({ ...item, push: false, list: listFromURL(url.href), returnThread: visit.data.returnThread,
    fragment, message: url.searchParams.get('message') })
  if (item.kind === 'thread') threads.setView(url.searchParams.get('view'))
}

// A cold file URL can also name a folder. Classify it before constructing
// its ancestors. A reload already has the exact three trails in its entry.
async function prepareLanding() {
  if (!globalThis.location?.href) return
  if (workspaceHistory.restored) {
    state.navigator = workspaceHistory.state.tab
    panels.st.side = sideItem()
    return
  }
  const url = new URL(migratePanelURL(location.href, savedLayout), location.href)
  if (url.searchParams.get('screen') === 'activity') {
    url.searchParams.delete('screen'); url.searchParams.set('modal', 'activity')
  }
  if (!isWide() && url.pathname === '/apps' && !pluginAppRoot(url.searchParams.get('url'))) url.searchParams.delete('url')
  const modal = modalFromURL(url), side = sideFromURL(url)
  const base = modalURL(url, null)
  if (isModalPath(base.pathname)) base.pathname = '/'
  base.searchParams.delete('side')
  const tab = placeFromURL(base)
  state.navigator = tab
  const list = listFromURL(base.href)
  const ancestors = list ? [filesHref(list)] : panelAncestors(base)
  const at = parseFilesPath(base.pathname)
  let item = itemFromURL(base)
  if (item?.kind === 'file' && !item.root.startsWith('@')) {
    try { if (isFolder(await page.files.stat(item.root, item.path))) item = null }
    catch { item = null }
  }
  workspaceHistory.start(tab, placeHref(tab))
  for (const href of ancestors) {
    if (href === placeHref(tab)) continue
    workspaceHistory.visit(at ? 'list' : 'main', href)
  }
  const href = base.pathname + base.search + base.hash
  if (at?.root === 'system') workspaceHistory.state.hiddenLocation = true
  else if (item) workspaceHistory.visit('main', href, { files: item.kind === 'file', threadView: base.searchParams.has('view') })
  else if (href !== placeHref(tab) && (at || base.searchParams.has('chats'))) workspaceHistory.visit('list', href)
  panels.st.side = side
  if (side) recordSide(side)
  // Keep launch parameters used by the fixture, import and sign-in flows.
  if (!at || at.root !== 'system') {
    const next = modalURL(new URL(withSide(base, side), url), modal)
    globalThis.history?.replaceState?.(globalThis.history.state, '', next.pathname + next.search + next.hash)
  }
}

function openModalAddress(sheet) {
  if (!sheet) return false
  if (sheet.kind === 'market') {
    modules.market.openMarket({ kind: sheet.k, q: sheet.q, id: sheet.id })
    if (sheet.install) modules.market.openLinkInstall({ link: sheet.install })
    return true
  }
  if (sheet.kind === 'activity') {
    page.openSheet({ kind: 'activity' })
    activity.load()
    return true
  }
  if (sheet.kind === 'settings') {
    page.goSettings(sheet.page || 'root', sheet.provider ?? null)
    if (sheet.account && state.sheet?.kind === 'settings') state.sheet.account = sheet.account
    if (sheet.detail) modules.settings.goSettingsDetail(sheet.detail.kind, sheet.detail.id, { fromReviewerPlugin: sheet.fromReviewerPlugin })
    if (sheet.archivedAgents) settingsProfiles.archived()
    schedule()
    return true
  }
  return false
}

function followPanelAddress(value, surface, { recordOpen = false } = {}) {
  const url = new URL(value, globalThis.location?.href ?? 'http://placeholder')
  const at = parseFilesPath(url.pathname)
  const host = surface === 'side' ? sidePanel.host : page
  if (at) return host.goFiles(at.root, at.path, { fragment: url.hash.slice(1) || null, list: listFromURL(url.href), panelLink: Boolean(surface) })
  const item = itemFromURL(url) ?? (surface && url.pathname === '/apps' ? { kind: 'catalog', id: 'apps' } : null)
  if (!item) {
    if (url.pathname === '/' && url.searchParams.get('chats') === 'archived') { openPlace('chats'); threads.showArchived(true); return true }
    return openPlace(placeFromURL(url))
  }
  return panels[surface === 'side' ? 'openSide' : 'openMain']({
    ...item,
    ...(recordOpen && item.kind === 'app' ? { recordOpen: true } : {}),
    view: url.searchParams.get('view'),
    message: url.searchParams.get('message'),
    focusMessage: true,
  })
}

panels.sideHost = sidePanel.host
// Markdown and ordinary in-app links use the route of the pane they came
// from. File references with their own resolver have already handled click.
root.addEventListener('click', event => {
  if (event.defaultPrevented || event.button || event.ctrlKey || event.metaKey || event.shiftKey || !globalThis.location?.href) return
  const link = event.target?.closest?.('a[href]')
  if (!link || link.hasAttribute('download') || (link.target && link.target !== '_self' && !link.closest('.md, .fs-preview, .tt-stream'))) return
  let url
  try { url = new URL(link.href, location.href) } catch { return }
  if (url.origin !== location.origin) return
  const modal = modalFromURL(url)
  if (modal) {
    if (event.altKey) return
    event.preventDefault()
    openModalAddress(modal)
    return
  }
  const item = itemFromURL(url)
  const appPlace = url.pathname === '/apps' || (url.pathname === '/' && (url.searchParams.get('chats') === 'archived' || url.searchParams.get('screen')?.startsWith('plugin:')))
  if (!item && !parseFilesPath(url.pathname) && !appPlace) return
  if (event.altKey && (!item || !panels.available())) return
  event.preventDefault()
  const originPanel = link.closest('[data-panel=side]') ? 'side' : 'main'
  const surface = event.altKey && panels.available() ? 'side'
    : item?.kind === 'app' && link.closest('.md, .fs-preview, .tt-stream')
      ? linkTarget(event, { wide: Boolean(panels.available()), panel: originPanel, overlay: Boolean(originPanel !== 'side' && state.sheet) })
      : originPanel
  followPanelAddress(url, surface, { recordOpen: item?.kind === 'app' })
})
// Capture before a control can stop propagation. This observes interaction
// without moving keyboard focus, changing navigation or rebuilding a mount.
function focusPanel(target) {
  const pane = target?.closest?.('.panel-pair > [data-panel]')
  if (pane) panels.focus(pane.getAttribute('data-panel'))
  else if (target?.closest?.('.workspace-list, .rail')) panels.focus('main')
}
root.addEventListener('pointerdown', event => {
  if (event.button !== 3 && event.button !== 4) focusPanel(event.target)
}, true)
root.addEventListener('focusin', event => focusPanel(event.target), true)
// Embedded apps and file previews own another document (often cross-origin).
// Their events cannot bubble here; entering one focuses its iframe element.
window.addEventListener('blur', () => {
  if (document.activeElement?.tagName === 'IFRAME') focusPanel(document.activeElement)
})
const { herePath, files, filesUploadChooser, chooseUpload, fileField, fileNameField, fileFieldFor, goFiles, proceedThen, openFileRef, refNotice, picker, pickFromFiles, applyTool, embeds, embedFor, loadEmbed, fileDictation, filesScreen, filesHome, loadGithub, githubStep, keepGithub, setupGithub, connectOrg, installGithub, refreshGithub, disconnectGithub, githubReturn, providerSignIn, connectKeys, orgField, orgAppField, DRAFT_MAX_PX, MAC, draft, editorDraft, openEditor, closeEditor, sendFromEditor, fileChooser, imageChooser, growDraft, submitDraft, attachStrip, chipSub, loginNotice, activeThread, composer, expandGlyph, editorNodes, menuPage, menuRootOf, menuOpen, openPage, openMenu, togglePlus, closeMenus, composerMenu, menuRow, menuSheet, menuGroups, menuPopover, lineKeys, keyOf, MINE_MAX_PX, MINE_SLACK_PX, fitMine, COPIED_MS, copyWithCue, copyButton, stepItems, stepChildren, itemNode, foldCard, stepNode, askLine, openBlocks, longToolDetails, toggleOpen, toolNode, toolDetail, fitToolOutputs, answeredLine, openTurns, toggleTurn, turnModelName, turnFacts, turnLine, settingsBody, settingsSheet, settingsItems, settingsDialog, settingsPlugins, settingsAppearance, goSettings, settingsBack, settingsHead, tile, settingsRoot, filesFolderFields, settingsFiles, settingsAgents, settingsProviders, settingsProvider, usageCard, providersWarn, integrationsWarn, listWords, settingsIntegrations, githubOutcome, connectCard, githubCard, GH_PILLS, githubPills, githubConfirm, githubLinks, nav, profileScreen, profileBody, desk, rail, listColumn, setCollapsed, mainPane, profilePane, filesPane, openSheet, closeSheet, sheetTop, SHEET_SETTLE_MS, pickerNodes, filesSheetNodes, sheetNodes } = page

function currentErrorPage(spec = {}) {
  if (spec.page) return spec.page
  if (state.sheet?.kind === 'settings') {
    const label = SETTINGS_SECTIONS.find(s => s.id === state.sheet.page)?.label
      ?? ({ providers: 'Connections', provider: 'Connections', 'api-keys': 'Connections › API keys', 'api-key': 'Connections › API keys', integrations: 'Connections', integration: 'Connections', update: 'About Loam', about: 'About Loam', 'whats-new': 'What’s new', plugins: 'Plugins', account: 'Account', agents: 'Agents', appearance: 'Appearance', notifications: 'Notifications', chats: 'Chats', files: 'Files' }[state.sheet.page])
    return label ? `Settings › ${label}` : 'Settings'
  }
  if (state.sheet?.kind === 'market') return 'Market'
  if (state.sheet?.kind === 'activity') return 'Activity'
  if (state.sheet?.kind === 'picker') return 'Files picker'
  if (spec.panel === 'side') {
    const sideScreen = sidePanel?.host?.state?.screen
    if (sideScreen === 'threads' && sidePanel?.threads?.st?.open) return 'Thread'
    if (sideScreen === 'files') return 'Files'
    if (sideScreen === 'apps') return 'Apps'
    if (sideScreen === 'profile') return 'Agent profile'
  }
  if (state.screen === 'threads' && threads.st.open) return 'Thread'
  if (state.screen === 'home' || state.screen === 'threads') return threads.st.archived ? 'Archived threads' : 'Chats'
  if (state.screen === 'files') return 'Files'
  if (state.screen === 'apps') return 'Apps'
  if (state.screen === 'profile') return 'Agent profile'
  if (state.screen.startsWith('plugin:')) return `Plugin (${state.screen.slice(7)})`
  return 'Loam'
}

const errorTracker = createErrorTracker()
configureErrorHandoff({
  tracker: errorTracker,
  redraw: schedule,
  state(spec = {}) {
    const panelName = spec.panel === 'side' ? 'side' : 'main'
    const ctrl = panelName === 'side' ? sidePanel?.threads : threads
    const open = ctrl?.st?.open ?? null
    const hasRealThread = Boolean(open?.thread?.id && !open.creating && !open.createFailed && open.thread.id !== 'new-thread')
    const deleted = open?.error === 'This thread was deleted.'
    const threadUsable = Boolean(hasRealThread && !open.readFailed && !deleted)
    const screenIsThreads = panelName === 'side' ? sidePanel?.host?.state?.screen === 'threads' : state.screen === 'threads'
    const envInThread = Boolean(!state.sheet && screenIsThreads && open)
    const fromThread = Boolean(spec.inThread ?? envInThread)
    const isThreadPage = fromThread || /^thread\b/i.test(String(spec.page || ''))
    const sourceThread = spec.thread ?? (isThreadPage ? open?.thread : null) ?? null
    const sourceThreadReal = Boolean(
      sourceThread?.id
      && sourceThread.id !== 'new-thread'
      && (!open || sourceThread.id !== open.thread?.id || (!open.creating && !open.createFailed)),
    )
    const threadTitle = isThreadPage && sourceThreadReal ? (sourceThread.title || '') : ''
    const route = isThreadPage && sourceThreadReal
      ? `/threads/${encodeURIComponent(sourceThread.id)}`
      : (globalThis.location?.pathname ?? '/')
    const agentsList = state.agents.list.length ? state.agents.list : (threads.catalog?.() ?? [])
    return {
      online: typeof globalThis.navigator?.onLine === 'boolean' ? globalThis.navigator.onLine : true,
      authExpired: authExpired(),
      serverReachable: errorTracker.serverReachable,
      brokerDown: state.brokerDown,
      connectionDown: Boolean(open?.connectionDown),
      onboarding: Boolean(onboarding.checking || onboarding.needed),
      fixture: Boolean(threads.st.fixture),
      agentsCanRun: state.agentAvailability?.agents_can_run !== false,
      agents: agentsList,
      providers: state.providers,
      attentionPersona: state.attentionPersona,
      version: state.loamVersion,
      inThread: envInThread,
      thread: open?.thread ?? null,
      threadTitle,
      threadUsable,
      page: currentErrorPage(spec),
      route,
    }
  },
  async send({ text, error_handoff, submission_id, target, sourceThreadTitle }) {
    for (const dlg of document.querySelectorAll?.('dialog[open]') ?? []) {
      try { dlg.close() } catch {}
    }
    closeVisualView()
    closeImageView()
    const created = await api('POST', '/threads', {
      persona: target.agent.id,
      title: errorThreadTitle(error_handoff?.page, sourceThreadTitle),
    })
    const threadId = created?.id ?? created?.thread?.id
    if (!threadId) throw new Error('Could not open a thread for your agent.')
    const answer = await api('PUT', `/threads/${encodeURIComponent(threadId)}/messages`, {
      text,
      submission_id,
      error_handoff,
    })
    for (const f of filesControllers()) { if (f.st.sheet) f.st.sheet = null }
    if (state.editor) page.closeEditor()
    if (state.sheet) page.closeSheet()
    await panels.openMain({ kind: 'thread', id: threadId })
    if (answer?.message) threads.acceptExternalMessage?.(threadId, answer.message)
    threads.load({ quiet: true }).catch(() => {})
    return answer
  },
})

registerPage({ ...coreScope, ui: { host: page } })
let previousSection = null
const pluginThemes = createPluginThemes({ theme, failed: (id, error) => { if (error) pluginLoader.failed(id, error); else pluginLoader.st.failures.delete(id) } })
pluginLoader = createPluginLoader({ registry, themes: pluginThemes, request: api, changed: schedule,
  ui: { ...sharedUI, ...chatUI, askAgentButton, errorBanner, errorActions, createSecretSettings, renderCard, menuSurface, audioSessionType, markdown, host: page, token: name => globalThis.getComputedStyle?.(document.documentElement).getPropertyValue(name).trim() },
  fallback: async () => (await (await fetch('/shipped-plugins.json')).json()).plugins,
  importer: url => import(url.startsWith('/plugins/') ? new URL('.' + url, import.meta.url).href : url),
})
pluginSettingsUI = createPluginSettings({ loader: pluginLoader, theme, host: page, changed: schedule })
// Files holds its own Markdown preview while a plugin that draws Markdown
// files is still starting (plugin-loader.js, `pending`).
files.pluginPending = (place) => pluginLoader.pending(place)
const pluginsReady = pluginLoader.refresh()
quickActions.refresh()


// ------------------------------------------------------------------- wiring

// Coming back is the moment this page has to act on, and a phone gives it
// several names: the tab becoming visible, a page restored from the
// back/forward cache, the network returning, the window regaining focus.
// Returning from sleep/background/offline passes `resync: true` so streams
// reopen right away instead of waiting out a ping timeout on a dead socket;
// `focus` leaves a healthy stream alone and only wakes a stale or waiting one.
function cameBack({ resync = false } = {}) {
  running.wake()
  if (authExpired()) return
  loadAgentAvailability()
  fitViewport()
  threads.tick(['threads', 'home', 'activity', 'profile'].includes(state.screen) || state.wide && state.navigator === 'chats', { resync, backoff: true })
  sidePanel.threads.tick(panels.visible() && sidePanel.host.state.screen === 'threads', { resync, backoff: true })
  schedule()
}

// The keyboard opening, the keyboard closing, the address bar collapsing, the
// phone turning: all of them are the visual viewport changing size or sliding
// over the layout one, and all of them are this. `resize` on the window is the
// browser that has no `visualViewport` to offer.
visual?.addEventListener('resize', fitViewport)
visual?.addEventListener('scroll', fitViewport)
// A window that changes width may have crossed the desktop threshold, which is
// read at draw time — so a resize asks for a draw as well as for the box.
window.addEventListener('resize', () => {
  fitViewport()
  schedule()
})
window.addEventListener('orientationchange', () => setTimeout(fitViewport, 200))
fitViewport()

// **Escape closes what is over the screen.** Found on the deployed app at
// 1280px, 2026-09-22: the New-chat dialog could not be dismissed with Escape
// and carries no close control of its own, so a click on the backdrop was the
// only way out of it — which is a dialog that has to be guessed at.
//
// One handler for both chromes and both layouts. The popover goes first because
// it is the thing on top when a menu has been opened over a screen; the sheet —
// which is what a dialog is made of, and what the phone draws along its bottom
// edge — goes second. Nothing about how a sheet is drawn changes: this is a key
// added for the windows that have a keyboard, and a phone that has one gets it
// too rather than being told it does not.
//
// It acts only when something is open, so the Escape that cancels an inline
// rename is still the field's own and is not answered twice.
document.addEventListener('keydown', event => historyShortcut(event, delta => {
  const back = delta < 0 && overlayBack()
  if (back) { back(); return true }
  if (state.sheet) return true
  const list = event.target?.closest?.('.workspace-list, .rail, .nav') || (!state.wide && workspaceHistory.state.front === 'list')
  workspaceHistory.go(delta, list ? 'list' : panels.focused())
  return true
}))

document.addEventListener('keydown', (event) => {
  if (event.key !== 'Escape') return
  const target = event.target?.closest?.('[data-panel="side"]') ? sidePanel.host : page
  const keyState = target.state
  // A take first: it is the thing in the field, and Escape is its ✕ — the
  // take goes and the field is what it was. Nothing else is open under a take,
  // because everything that opens one is disabled while it runs.
  event.panel = target.panelId
  registry.emit('key.escape', event)
  if (event.defaultPrevented) return
  if (document.querySelector?.('dialog[open]')) return
  if (keyState.pop) {
    keyState.pop = null
    schedule()
  } else if (keyState.sheet) {
    target.closeSheet()
  } else if (keyState.editor) {
    // Last, because it is the screen everything else opens *over*. Escape out of
    // it keeps the words, exactly as Done does — there is one draft and nothing
    // here to discard.
    target.closeEditor()
  } else if (!event.defaultPrevented && ['home', 'threads'].includes(state.screen) && threads.st.archived && (state.wide || !threads.st.open)) {
    if (!workspaceHistory.go(-1, 'list')) threads.showArchived(false)
  } else return
  event.preventDefault?.()
})

document.addEventListener('visibilitychange', () => {
  // The browser let the screen's wake lock go when the page was hidden; a take
  // still recording asks for it again.
  if (document.visibilityState === 'visible') {
    sendKeys.refresh()
    registry.emit('page.visible', {})
    cameBack({ resync: true })
  }
  // Going away is leaving the chat as far as the mark is concerned: a phone
  // locked mid-turn has read what is on its screen, and a throttle that had not
  // fired yet would take that reading with it.
})
document.addEventListener('resume', () => cameBack({ resync: true }))
// A tab being closed is the same moment, and it is the one a `visibilitychange`
// is not promised for on every browser.
// A file dropped anywhere but a chat. The browser's own answer to that is to
// navigate to the file, which throws the page away — the draft, the chips and
// the open stream with it — so the document swallows it and nothing else
// happens. The chat's own handlers run first and take the ones meant for it;
// these two are what is left.
//
// `dragover` has to be refused as well as `drop`: a browser that is not told a
// drop is allowed sends no drop event and navigates anyway.
const swallow = (event) => {
  if (!carriesFiles(event.dataTransfer)) return
  event.preventDefault?.()
}
document.addEventListener('dragover', swallow)
document.addEventListener('drop', (event) => {
  swallow(event)
  // A drop that missed the chat still ended the drag, and a tint left behind
  // would be the page saying a file is still in the air.
  if (!state.dragging) return
  state.dragging = false
  schedule()
})
// A drag that leaves the window altogether reports no node it went to. The same
// clearing, for the one way out that sends no drop at all.
document.addEventListener('dragleave', (event) => {
  if (!state.dragging || event.relatedTarget) return
  state.dragging = false
  schedule()
})

window.addEventListener('pageshow', (event) => cameBack({ resync: event?.persisted !== false }))
window.addEventListener('online', () => {
  errorTracker.resetReachability(true)
  loadHealth()
  cameBack({ resync: true })
})
window.addEventListener('offline', () => {
  errorTracker.resetReachability(false)
  threads.offline()
  sidePanel.threads.offline()
  schedule()
})
window.addEventListener('focus', () => cameBack())
let connectionType = globalThis.navigator?.connection?.type
globalThis.navigator?.connection?.addEventListener?.('change', () => {
  const next = globalThis.navigator?.connection?.type
  const switched = next !== undefined && connectionType !== undefined && next !== connectionType
  connectionType = next
  cameBack({ resync: switched })
})

// A slow heartbeat, for a page left open on a desk: none of the events above
// fires when a connection dies under a page nobody touched. It also redraws,
// which is what moves "5m" on to "6m".
const pageHeartbeat = setInterval(() => {
  running.wake()
  if (document.visibilityState !== 'hidden') {
    loadAgentAvailability()
    threads.tick(['threads', 'home', 'activity', 'profile'].includes(state.screen) || state.wide && state.navigator === 'chats')
    sidePanel.threads.tick(panels.visible() && sidePanel.host.state.screen === 'threads')
    activity.tick(state.sheet?.kind === 'activity')
    if (state.screen === 'profile') { profileActivity.tick(true); profiles.refresh() }
    if (['agent', 'reviewer'].includes(state.sheet?.detail?.kind)) settingsProfiles.refresh()
    if (state.sheet?.detail?.kind === 'engineer' || state.sheet?.detail?.kind === 'agent' && settingsProfiles.st.tab === 'Activity') engineerActivity.tick(true)
    schedules.tick(state.screen === 'profile' && profiles.st.manageSchedules || state.sheet?.detail?.kind === 'agent' && settingsProfiles.st.manageSchedules)
  }
  schedule()
}, 5000)

// A sign-in in progress, asked after: there is no stream for a login flow.
// Activity also refreshes on the heartbeat because its interface is JSON.
const loginHeartbeat = setInterval(() => page.providerSignIn.poll(), 1000)

async function loadOwner() {
  const value = await api('GET', '/owner', undefined, { quiet: true })
  setOwner(value)
  if (typeof value?.loam_version === 'string' && value.loam_version.trim()) state.loamVersion = value.loam_version.trim()
  syncFirstUse(value.used_controls, control => api('POST', '/owner/used-controls', { control }))
}
try { await loadOwner() } catch { /* Unknown owner stays unknown; focus retries the runtime. */ }
window.addEventListener('focus', () => loadOwner().then(schedule).catch(() => {}))
loadHealth()
loadAttentionPersona()
loadAgentAvailability()
running.start()
await prepareLanding()
const landingURL = new URL(globalThis.location?.href ?? 'http://placeholder')
const landingItem = itemFromURL(landingURL)
if (landingURL.searchParams.get('threads') === 'fixture') threads.preview()
else {
  const listing = threads.load()
  // Use the runtime's starter marker, never a browser-local setup flag. A
  // finished hello stays put, and an explicit address keeps its destination.
  await Promise.all([listing, loadProviders()])
  const hello = threads.st.threads.find(row => row.hello === true)
  if (hello) {
    try {
      const record = await api('GET', `/threads/${encodeURIComponent(hello.id)}?seen=0`)
      if (untouchedHello(record)) {
        onboarding.listOnPhone = record.messages.some(hasFirstMinuteGreeting)
        onboarding.hello = hello.id
        onboarding.needed = !state.providers.some(p => ['claude-code', 'codex', 'antigravity', 'opencode'].includes(p.id) && p.connected)
        if (!onboarding.needed && (isWide() || !onboarding.listOnPhone) && !workspaceHistory.restored && landingURL.pathname === '/' && !landingURL.search && !landingURL.hash) await threads.open(hello.id)
      }
    } catch { /* An unavailable starter leaves ordinary Chats accessible. */ }
  }
  if (globalThis.location?.href) {
    showList({ focus: false })
    if (workspaceHistory.current('main')) restoreSurface('main')
  }
  if (!workspaceHistory.current('main')) {
    const session = sessionFromAddress(landingURL) ?? (!onboarding.hello && !parseFilesPath(landingURL.pathname) ? lastClassicSession : null)
    if (session) openImportedSession(session)
  }
}
onboarding.checking = false
activity.load()
loadLimits()
loadAgents()
page.loadGithub()
// Back from GitHub, at one of the two paths it was told to send the browser to.
page.githubReturn()

// Ordinary launches start on Chats. Explicit thread/Files addresses remain
// choices, and a pre-retirement stored session is resolved once into its
// imported thread above before the obsolete storage key is forgotten.
const landedOn = parseFilesPath(page.herePath())
if (landedOn && !globalThis.location?.href) {
  state.navigator = 'files'
  page.goFiles(landedOn.root, landedOn.path, { push: false })
} else render()
// Initial main routing may finish after the saved side was mounted during
// startup. With no interaction yet, the restored side owns attention.
if (panels.st.side) panels.focus('side')
appModalHistory.restore()

function appThemeState(frame) {
  const el = document.documentElement
  const look = el?.dataset?.look || 'latte'
  const mode = el?.dataset?.theme === 'dark' ? 'dark' : 'light'
  const options = {}
  for (const attr of el?.attributes ?? []) {
    if (attr.name.startsWith('data-option-')) options[attr.name.slice('data-option-'.length)] = attr.value
  }
  const frameKind = frame?.closest?.('.pane') ? 'pane' : 'phone'
  const tryTheme = document.querySelector?.(`link[href^="/api/marketplace/${look}/theme.css"]`)
    ? `/api/marketplace/${look}/theme.css` : null
  const tryFonts = document.querySelector?.(`link[href^="/api/marketplace/${look}/fonts.css"]`)
    ? `/api/marketplace/${look}/fonts.css` : null
  let safe = { top: 0, right: 0, bottom: 0, left: 0 }
  if (frameKind === 'phone' && typeof globalThis.getComputedStyle === 'function' && el) {
    const cs = getComputedStyle(el)
    const scale = uiScale() || 1
    const px = (name) => {
      const n = parseFloat(cs.getPropertyValue(name))
      return Number.isFinite(n) && n > 0 ? Math.round(n / scale) : 0
    }
    safe = { top: 0, right: px('--safe-inset-right'), bottom: px('--safe-inset-bottom'), left: px('--safe-inset-left') }
  }
  return { look, mode, options, frame: frameKind, themeCss: tryTheme, fontsCss: tryFonts, safe }
}

async function openAppHostTarget(resolved, { where = 'auto', originPanel = 'main' } = {}) {
  if (state.sheet) page.closeSheet()
  if (resolved.kind === 'settings') {
    const modal = modalFromURL(new URL(resolved.href, globalThis.location?.origin || 'http://placeholder'))
    if (modal) openModalAddress(modal)
    return
  }
  const surface = openSurface({ where, originPanel, canSide: Boolean(panels.available()) })
  if (resolved.kind === 'thread') {
    panels[surface === 'side' ? 'openSide' : 'openMain']({
      kind: 'thread',
      id: resolved.id,
      message: resolved.message,
      focusMessage: Boolean(resolved.message),
    })
    return
  }
  if (resolved.kind === 'app') {
    panels[surface === 'side' ? 'openSide' : 'openMain']({
      kind: 'app',
      url: resolved.url,
      recordOpen: true,
    })
    return
  }
  if (resolved.kind === 'file') {
    if (!resolved.path) {
      if (surface === 'side' && panels.available()) {
        panels.openSide({ kind: 'directory', id: filesHref(resolved.root, '') })
      } else {
        page.goFiles(resolved.root, '', { isFile: false, panelLink: true })
      }
      return
    }
    let row = null
    let folder = false
    if (!resolved.root.startsWith('@')) {
      try {
        row = await page.files.stat(resolved.root, resolved.path)
        folder = isFolder(row)
      } catch { /* Missing file: open as file so Files renders its calm 404 screen. */ }
    }
    if (folder) {
      if (surface === 'side' && panels.available()) {
        panels.openSide({ kind: 'directory', id: filesHref(resolved.root, resolved.path) })
      } else {
        page.goFiles(resolved.root, resolved.path, { isFile: false, row, panelLink: true })
      }
      return
    }
    panels[surface === 'side' ? 'openSide' : 'openMain']({
      kind: 'file',
      root: resolved.root,
      path: resolved.path,
      row,
      fragment: resolved.heading,
    })
  }
}

function openAppHostDraft({ agent, text }) {
  if (state.sheet) page.closeSheet()
  coreScope.commands.run('section.open', { id: 'chats' })
  coreScope.commands.run('chat.draft', { agent, text })
}

appHostBridge = createAppHostBridge({
  getThemeState: appThemeState,
  openTarget: openAppHostTarget,
  openDraft: openAppHostDraft,
})

const pendingAppDraft = !onboarding.needed && landingURL.pathname === '/' ? consumePendingAppDraft() : null
if (pendingAppDraft) openAppHostDraft(pendingAppDraft)

function activeVisibleThreads() {
  if (document.visibilityState !== 'visible') return []
  if (authExpired() || onboarding.needed || state.sheet) return []
  const ids = []
  const mainVisible = isWide() || workspaceHistory.state.front === 'main'
  if (mainVisible && state.mainItem?.kind === 'thread' && state.mainItem.id) {
    ids.push(state.mainItem.id)
  }
  if (panels.visible() && panels.st.side?.kind === 'thread' && panels.st.side.id) {
    if (!ids.includes(panels.st.side.id)) ids.push(panels.st.side.id)
  }
  return ids
}

function openNotificationTarget(data) {
  if (!data || typeof data !== 'object') return false
  if (state.sheet) page.closeSheet()
  if (typeof data.thread === 'string' && data.thread) {
    panels.openMain({ kind: 'thread', id: data.thread })
    return true
  }
  if (typeof data.file === 'string' && data.file) {
    page.goFiles('vault', data.file, { isFile: true })
    return true
  }
  if (typeof data.url === 'string' && data.url) {
    const pathname = data.url.split('?', 1)[0].split('#', 1)[0]
    const tid = threadFromPath(pathname)
    if (tid) {
      panels.openMain({ kind: 'thread', id: tid })
      return true
    }
    const parsedFile = parseFilesPath(pathname)
    if (parsedFile?.root) {
      page.goFiles(parsedFile.root, parsedFile.path, { isFile: Boolean(parsedFile.path) })
      return true
    }
  }
  return false
}

coreScope.events.on('card.updated', e => pendingCards.applyEvent(e))
coreScope.events.on('update.whats_new', e => whatsNew.applyEvent(e))
pendingCards.load({ quiet: true })
whatsNew.load({ quiet: true })

if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('/sw.js')
    .then(() => notifications.initPresence(activeVisibleThreads))
    .catch(() => {})
}

window.addEventListener('loam:signin', () => {
  clearInterval(pageHeartbeat); clearInterval(loginHeartbeat)
  notifications.stopPresence()
  appHostBridge?.dispose()
  running.stop(); threads.pause(); sidePanel.threads.pause(); registry.emit('page.leaving', {}); pluginLoader.dispose()
  schedule()
})

// App size uses the host preference rather than the browser's own zoom.
document.addEventListener('keydown', (event) => theme.key(event, theme.kind === 'desktop'))
window.addEventListener('focus', () => { theme.refresh(); pluginLoader.refresh(); quickActions.refresh(); whatsNew.load({ quiet: true }); notifications.syncPresence(activeVisibleThreads()); if (state.navigator === 'files' && !page.files.st.root) page.files.loadRecent() })
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'hidden') {
    theme.save()
    notifications.syncPresence([], { keepalive: true })
  } else {
    theme.refresh()
    whatsNew.load({ quiet: true })
    notifications.syncPresence(activeVisibleThreads(), { force: true })
  }
})

window.addEventListener('pagehide', () => {
  theme.save()
  notifications.syncPresence([], { keepalive: true })
})

// A notification may carry a live visibility check, an open target, or a legacy session ID.
navigator.serviceWorker?.addEventListener?.('message', (event) => {
  const data = event.data
  if (!data || typeof data !== 'object') return
  if (data.type === 'loam:notification-check') {
    const threadId = typeof data.thread === 'string' ? data.thread : ''
    event.ports?.[0]?.postMessage?.({ visible: Boolean(threadId && activeVisibleThreads().includes(threadId)) })
    return
  }
  if (data.type === 'loam:notification-open') {
    const handled = openNotificationTarget(data)
    event.ports?.[0]?.postMessage?.({ handled })
    return
  }
  const id = data.session_id
  if (typeof id === 'string') openImportedSession(id)
})

// Core boot and healthy plugins progress while another package is loading.
await pluginsReady
