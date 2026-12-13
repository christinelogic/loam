// Dictation's server half, against a Gemini that is only a recording. No
// microphone, no audio that means anything, no key that spends anything and no
// network beyond loopback: what is proved is what this plugin sends Gemini
// (one-pass Flash primary, verbatim fallback), what it hands the page back,
// and that every failure is a sentence and not a crash.

import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { once } from 'node:events'

import { createApp } from '../src/server.js'
import { readConfig } from './key-fixture.js'
import {
  FLASH_MODEL,
  TRANSCRIBE_MAX_BYTES,
  TRANSCRIBE_MODEL,
  VOCABULARY_MAX_TERMS,
  cleanLanguage,
  cleanVocabulary,
  geminiType,
} from '../../plugins/_listed/dictation/server/transcribe.js'
import { dictationApp } from './audio-servers.mjs'
import { shut, logInto, unreachableServer } from './harness.js'

const KEY = 'test-gemini-key-not-a-real-one'

const said = (text) => ({
  id: 'interactions/fake',
  status: 'completed',
  steps: [
    { type: 'user_input', content: [{ type: 'audio', mime_type: 'audio/webm' }] },
    { type: 'thought' },
    { type: 'model_output', content: [{ type: 'text', text }] },
  ],
})

async function fakeGemini(answer = () => [200, said('Hello Ada, the deploy is done.')]) {
  const seen = []
  const server = http.createServer(async (req, res) => {
    const chunks = []
    for await (const c of req) chunks.push(c)
    const raw = Buffer.concat(chunks).toString('utf8')
    const call = { method: req.method, path: req.url, key: req.headers['x-goog-api-key'], body: JSON.parse(raw || 'null') }
    seen.push(call)
    const [status, body] = answer(call, seen.length)
    res.writeHead(status, { 'content-type': 'application/json' })
    res.end(JSON.stringify(body))
  })
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  return { server, seen, url: `http://127.0.0.1:${server.address().port}` }
}

async function appWith(env) {
  return dictationApp(env)
}

async function coreWith(env) {
  const lines = []
  const { server } = createApp({ config: readConfig(env), log: logInto(lines) })
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  return { server, lines, url: `http://127.0.0.1:${server.address().port}` }
}

async function rig(t, answer) {
  const gemini = await fakeGemini(answer)
  const app = await appWith({ GEMINI_API_KEY: KEY, GEMINI_API_URL: gemini.url })
  t.after(async () => {
    await shut(app.server)
    await shut(gemini.server)
  })
  return { gemini, app }
}

const AUDIO = Buffer.from([0x1a, 0x45, 0xdf, 0xa3, 1, 2, 3, 4, 5, 6])

function post(app, { body = AUDIO, type = 'audio/webm;codecs=opus', vocabulary, style, language } = {}) {
  const headers = { 'content-type': type }
  if (vocabulary !== undefined) {
    headers['x-vocabulary'] = typeof vocabulary === 'string' ? vocabulary : encodeURIComponent(JSON.stringify(vocabulary))
  }
  if (style !== undefined) headers['x-dictation-style'] = style
  if (language !== undefined) headers['x-dictation-language'] = language
  return fetch(`${app.url}/transcribe`, { method: 'POST', headers, body })
}

test('a take goes to Gemini Flash inline in one pass with the style prompt and terms', async (t) => {
  const { gemini, app } = await rig(t)
  const res = await post(app, { vocabulary: ['Ada', 'Loam', '  Ada ', 42, ''] })
  assert.equal(res.status, 200)
  const out = await res.json()
  assert.deepEqual(out, { text: 'Hello Ada, the deploy is done.', biased: true, model: FLASH_MODEL, style: 'clean' })

  assert.equal(gemini.seen.length, 1)
  const [call] = gemini.seen
  assert.equal(call.method, 'POST')
  assert.equal(call.path, '/v1beta/interactions')
  assert.equal(call.key, KEY, 'the key went out in the header Gemini reads')
  assert.equal(call.body.model, FLASH_MODEL)
  assert.equal(call.body.store, false)
  assert.deepEqual(call.body.input, [{ type: 'user_input', content: [{ type: 'audio', mime_type: 'audio/webm', data: AUDIO.toString('base64') }] }])
  assert.match(call.body.system_instruction, /Ada\nLoam/)
  assert.doesNotMatch(call.body.system_instruction, /Ada\nLoam\nAda/)
})

test('the key never reaches the browser', async (t) => {
  const { app } = await rig(t)
  const res = await post(app)
  const text = await res.text()
  assert.doesNotMatch(text, new RegExp(KEY))
  for (const [name, value] of res.headers) assert.doesNotMatch(String(value), new RegExp(KEY), `header ${name}`)
})

test('no terms omits the names list from the prompt, and a malformed header is no terms', async (t) => {
  const { gemini, app } = await rig(t)
  assert.equal((await post(app)).status, 200)
  assert.equal((await post(app, { vocabulary: '%E0%A4%A' })).status, 200)
  assert.equal((await post(app, { vocabulary: encodeURIComponent('{"not":"a list"}') })).status, 200)
  for (const call of gemini.seen) {
    assert.doesNotMatch(call.body.system_instruction, /Names and terms the speaker uses/)
  }
  const res = await post(app)
  assert.equal((await res.json()).biased, false)
})

test('when Flash fails, fallback uses verbatim mode and retries without vocabulary or language if rejected', async (t) => {
  const { gemini, app } = await rig(t, (call) => {
    if (call.body.model === FLASH_MODEL) return [500, { error: { code: 500, message: 'Flash busy' } }]
    const tc = call.body.generation_config.transcription_config
    assert.equal(tc.mode, 'verbatim')
    if (tc.custom_vocabulary) return [400, { error: { code: 400, message: 'custom_vocabulary invalid' } }]
    if (tc.language_codes) return [400, { error: { code: 400, message: 'unsupported language code' } }]
    return [200, said('Plain words.')]
  })
  const res = await post(app, { vocabulary: ['Ada'], language: 'xx-ZZ' })
  assert.equal(res.status, 200)
  const out = await res.json()
  assert.deepEqual(out, {
    text: 'Plain words.',
    biased: false,
    model: TRANSCRIBE_MODEL,
    style: 'clean',
    fallback: { why: 'Gemini answered with an error (500)' },
  })
  assert.equal(gemini.seen.length, 4)
  assert.deepEqual(gemini.seen[3].body.generation_config.transcription_config, { mode: 'verbatim' })
})

function postForm(app, { audio = AUDIO, type = 'audio/webm;codecs=opus', terms, fields = null } = {}) {
  const form = new FormData()
  if (audio !== null) form.append('audio', new Blob([audio], { type }), 'take')
  if (terms !== undefined) form.append('terms', typeof terms === 'string' ? terms : JSON.stringify(terms))
  for (const [k, v] of Object.entries(fields ?? {})) form.append(k, v)
  return fetch(`${app.url}/transcribe`, { method: 'POST', body: form })
}

test('the terms ride in the multipart body with no header cap, past 1,000 terms in the Flash prompt', async (t) => {
  const { gemini, app } = await rig(t)
  const thousand = Array.from({ length: VOCABULARY_MAX_TERMS }, (_, i) => `Name${String(i).padStart(4, '0')}`)
  assert.ok(encodeURIComponent(JSON.stringify(thousand)).length > 6000)
  const res = await postForm(app, { terms: ['Ada', 'Grace', 'Hopper', ' Ada ', 7, ...thousand] })
  assert.equal(res.status, 200)
  assert.deepEqual(await res.json(), { text: 'Hello Ada, the deploy is done.', biased: true, model: FLASH_MODEL, style: 'clean' })

  assert.equal(gemini.seen.length, 1)
  const { body } = gemini.seen[0]
  assert.equal(body.model, FLASH_MODEL)
  assert.match(body.system_instruction, /Ada\nGrace\nHopper\nName0000/)
  assert.match(body.system_instruction, /Name0999/)
  const line = app.lines.find((l) => l.event === 'transcribe')
  assert.equal(line.terms, VOCABULARY_MAX_TERMS + 3)
  assert.equal(line.mime, 'audio/webm;codecs=opus', 'the log named the envelope rather than the audio')
  assert.doesNotMatch(JSON.stringify(app.lines), /Hopper/, 'a term reached the log')
})

test('a form with no audio part is a 400, and terms that are not a list are no terms', async (t) => {
  const { gemini, app } = await rig(t)
  let res = await postForm(app, { audio: null, terms: ['Ada'] })
  assert.equal(res.status, 400)
  assert.match((await res.json()).error, /no audio/)
  res = await postForm(app, { audio: null, fields: { audio: 'not a file' } })
  assert.equal(res.status, 400)
  assert.equal(gemini.seen.length, 0)

  for (const terms of ['{"not":"a list"}', 'not json', undefined]) {
    res = await postForm(app, { terms })
    assert.equal(res.status, 200, String(terms))
  }
  for (const call of gemini.seen) assert.doesNotMatch(call.body.system_instruction, /Names and terms the speaker uses/)
})

test('a form keeps the audio’s own refusals: over the cap is 413, a video is 415', async (t) => {
  const { gemini, app } = await rig(t)
  let res = await postForm(app, { audio: Buffer.alloc(TRANSCRIBE_MAX_BYTES + 1), terms: ['Ada'] })
  assert.equal(res.status, 413)
  assert.match((await res.json()).error, /over 12 MB/)
  res = await postForm(app, { type: 'video/webm' })
  assert.equal(res.status, 415)
  res = await postForm(app, { audio: Buffer.alloc(TRANSCRIBE_MAX_BYTES), terms: ['Ada'] })
  assert.equal(res.status, 200, 'a take at the cap with its terms beside it was refused')
  assert.equal(gemini.seen.length, 1)
})

test('with no key, the page is told so and nothing is sent', async (t) => {
  const gemini = await fakeGemini()
  const app = await appWith({ GEMINI_API_URL: gemini.url })
  t.after(async () => {
    await shut(app.server)
    await shut(gemini.server)
  })
  const res = await post(app)
  assert.equal(res.status, 503)
  assert.match((await res.json()).error, /Gemini API key. Add a Google key under API keys, in Settings › Connections./)
  assert.equal(gemini.seen.length, 0)
})

test('an empty take, a take over the cap and a type Gemini cannot read are each a sentence, and none is sent', async (t) => {
  const { gemini, app } = await rig(t)

  let res = await post(app, { body: Buffer.alloc(0) })
  assert.equal(res.status, 400)
  assert.match((await res.json()).error, /empty/)

  res = await post(app, { body: Buffer.alloc(TRANSCRIBE_MAX_BYTES + 1) })
  assert.equal(res.status, 413)
  assert.match((await res.json()).error, /over 12 MB/)

  res = await post(app, { type: 'video/webm' })
  assert.equal(res.status, 415)
  assert.match((await res.json()).error, /video\/webm/)

  assert.equal(gemini.seen.length, 0)
})

test('a take exactly at the cap is taken', async (t) => {
  const { gemini, app } = await rig(t)
  const res = await post(app, { body: Buffer.alloc(TRANSCRIBE_MAX_BYTES) })
  assert.equal(res.status, 200)
  assert.equal(gemini.seen.length, 1)
})

test('when both Flash and verbatim fallback refuse, fail, or hear nothing, a sentence is returned without crashing', async (t) => {
  const answers = [
    [429, { error: { code: 429, message: 'Resource has been exhausted' } }],
    [429, { error: { code: 429, message: 'Resource has been exhausted' } }],
    [500, { error: { code: 500, message: 'Internal error' } }],
    [500, { error: { code: 500, message: 'Internal error' } }],
    [200, { status: 'failed', steps: [] }],
    [200, { status: 'failed', steps: [] }],
    [200, said('   ')],
    [200, said('   ')],
  ]
  const { app } = await rig(t, (call, n) => answers[n - 1])

  let res = await post(app)
  assert.equal(res.status, 429)
  assert.match((await res.json()).error, /Resource has been exhausted/)

  res = await post(app)
  assert.equal(res.status, 502)
  assert.match((await res.json()).error, /\(500\): Internal error/)

  res = await post(app)
  assert.equal(res.status, 502)
  assert.match((await res.json()).error, /did not finish/)

  res = await post(app)
  assert.equal(res.status, 422)
  assert.match((await res.json()).error, /no words/)

  assert.equal((await fetch(`${app.url}/up`)).status, 200)
})

test('a Gemini that cannot be reached is a 502 with a sentence', async (t) => {
  const gone = await unreachableServer()
  const app = await appWith({ GEMINI_API_KEY: KEY, GEMINI_API_URL: gone.url })
  t.after(async () => {
    await shut(app.server)
    await shut(gone.server)
  })
  const res = await post(app)
  assert.equal(res.status, 502)
  assert.match((await res.json()).error, /could not be reached/)
})

test('the recorder’s container is named the way Gemini names it', () => {
  assert.equal(geminiType('audio/webm;codecs=opus'), 'audio/webm')
  assert.equal(geminiType('audio/ogg; codecs=opus'), 'audio/ogg')
  assert.equal(geminiType('audio/mp4'), 'audio/m4a')
  assert.equal(geminiType('AUDIO/WEBM'), 'audio/webm')
  assert.equal(geminiType('video/webm'), null)
  assert.equal(geminiType(undefined), null)
})

test('cleanLanguage extracts a valid BCP-47 tag and drops junk', () => {
  assert.equal(cleanLanguage('en-US'), 'en-US')
  assert.equal(cleanLanguage('en_GB,en;q=0.9'), 'en-GB')
  assert.equal(cleanLanguage('fr'), 'fr')
  assert.equal(cleanLanguage('zh-Hans-CN'), 'zh-Hans-CN')
  for (const bad of [undefined, null, '', 'not a lang!', 'a', '1234', 'x'.repeat(40)]) {
    assert.equal(cleanLanguage(bad), null, String(bad))
  }
})

test('the terms are capped, deduplicated and kept to names', () => {
  const many = Array.from({ length: 1200 }, (_, i) => `term${i}`)
  assert.equal(cleanVocabulary(many).length, VOCABULARY_MAX_TERMS)
  assert.equal(cleanVocabulary(many, Infinity).length, 1200)
  assert.deepEqual(cleanVocabulary(['Ada', 'ada', 'x'.repeat(81), 'Two  words']), ['Ada', 'Two words'])
  assert.deepEqual(cleanVocabulary('Ada'), [])
})

// ------------------------------------------------ the retired doors

test('the retired doors: /api/dictate, /api/dictation-setup and /api/transcribe are unknown to the app', async (t) => {
  const gemini = await fakeGemini()
  const app = await coreWith({ GEMINI_API_KEY: KEY, GEMINI_API_URL: gemini.url, DICTATION_TOKEN: 'a-token-nobody-reads' })
  t.after(async () => {
    await shut(app.server)
    await shut(gemini.server)
  })
  const asked = [
    ['POST', '/api/dictate', { authorization: 'Bearer a-token-nobody-reads', 'content-type': 'audio/webm' }, AUDIO],
    ['POST', '/api/dictate', { 'content-type': 'audio/webm' }, AUDIO],
    ['GET', '/api/dictate', {}, undefined],
    ['GET', '/api/dictation-setup', {}, undefined],
    ['POST', '/api/transcribe', { 'content-type': 'audio/webm' }, AUDIO],
  ]
  for (const [method, path, headers, body] of asked) {
    const res = await fetch(`${app.url}${path}`, { method, headers, body })
    assert.equal(res.status, 404, `${method} ${path}`)
    assert.deepEqual(await res.json(), { error: `no such route: ${method} ${path}` })
  }
  assert.equal(gemini.seen.length, 0, 'a take went to Gemini through the app')
  assert.doesNotMatch(JSON.stringify(app.lines), /a-token-nobody-reads/)
})

test('a path with a dot segment is refused before it is normalised into another route', async (t) => {
  const app = await coreWith({})
  t.after(() => shut(app.server))
  const { port } = new URL(app.url)
  for (const path of ['/api/transcribe/../health', '/api/transcribe/%2e%2e/health', '/api/x/./../health', '/./up']) {
    for (const method of ['GET', 'POST']) {
      const status = await new Promise((resolve, reject) => {
        const req = http.request({ host: '127.0.0.1', port, method, path }, (res) => {
          res.resume()
          res.on('end', () => resolve(res.statusCode))
        })
        req.on('error', reject)
        req.end()
      })
      assert.equal(status, 400, `${method} ${path}`)
    }
  }
})
