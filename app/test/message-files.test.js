import test from 'node:test'
import assert from 'node:assert/strict'
import { attachmentFilePath } from '../public/attach.js'
import { messageFiles } from '../public/chat-ui.js'
import { h, morph } from '../public/ui.js'
import { installDom, settle, clearWrites, sinceSettled } from './fakedom.js'
import { all } from './browser.js'

test('message downloads use root-relative paths without changing attachment records', () => {
  const suffix = '98_ATTACHMENTS/preview/Team notes.png'
  for (const value of [suffix, `/some/root/${suffix}`, `/${suffix}`]) assert.equal(attachmentFilePath(value), suffix)
  assert.equal(attachmentFilePath('Notes/image.png'), 'Notes/image.png')
  for (const value of ['', null, '/unknown/image.png', '/root/98_ATTACHMENTS/../secret', 'a/./b', 'a\\b', 'a\u0000b']) assert.equal(attachmentFilePath(value), null, String(value))
  installDom()
  const host = h('div'), files = [{ path: `/some/root/${suffix}`, name: 'Team notes.png', type: 'image/png' }]
  morph(host, messageFiles(files))
  const link = all(host, 'message-image')[0]
  const url = new URL(link.getAttribute('href'), 'http://fixture')
  assert.equal(url.pathname, '/api/files/download')
  assert.equal(url.searchParams.get('root'), 'vault')
  assert.equal(url.searchParams.get('path'), suffix)
  assert.equal(files[0].path, `/some/root/${suffix}`)
})

test('redraws retain image nodes and the frame and caption after a failure', () => {
  installDom()
  const host = h('div'), files = [{ path: '98_ATTACHMENTS/preview/one.png', name: 'one.png', type: 'image/png' }]
  morph(host, messageFiles(files))
  const link = all(host, 'message-image')[0], image = link.firstChild
  settle(host); clearWrites()
  for (let i = 0; i < 20; i++) morph(host, messageFiles(files))
  assert.equal(all(host, 'message-image')[0].firstChild, image)
  assert.deepEqual(sinceSettled(), [])
  image.__on.error({ target: image })
  clearWrites()
  for (let i = 0; i < 20; i++) morph(host, messageFiles(files))
  assert.equal(all(host, 'message-image')[0], link)
  assert.equal(link.firstChild, image)
  assert.equal(link.getAttribute('href'), null)
  assert.ok(link.getAttribute('class').includes('missing'))
  assert.equal(all(host, 'reply-image-missing')[0].textContent, 'Image no longer available')
  assert.equal(all(host, 'message-image-name')[0].textContent, 'one.png')
  assert.deepEqual(sinceSettled(), [])
  // A changed record updates its displayed name rather than retaining stale DOM.
  files[0].name = 'renamed.png'
  morph(host, messageFiles(files))
  assert.equal(all(host, 'message-image-name')[0].textContent, 'renamed.png')
})

test('a thread read again keeps a message’s pictures: same message, same files, same nodes', () => {
  installDom()
  const host = h('div'), first = [{ path: 'Images/a.png', name: 'a.png', type: 'image/png' }]
  morph(host, messageFiles(first, 't:m2'))
  const image = all(host, 'message-image')[0].firstChild
  const again = first.map(f => ({ ...f }))
  morph(host, messageFiles(again, 't:m2'))
  assert.equal(all(host, 'message-image')[0].firstChild, image)
  const changed = [{ path: 'Images/b.png', name: 'b.png', type: 'image/png' }]
  morph(host, messageFiles(changed, 't:m2'))
  const replacement = all(host, 'message-image')[0].firstChild
  assert.match(replacement.getAttribute('src'), /b\.png/, 'other files are drawn as themselves')
  morph(host, messageFiles(changed, 't:m2'))
  assert.equal(all(host, 'message-image')[0].firstChild, replacement)
})

test('audio attachments render as file chips and never as broken images', () => {
  installDom()
  const host = h('div')
  const files = [
    { path: '/vault/98_ATTACHMENTS/telegram/2026-12-12/voice.ogg', name: 'voice.ogg', size: 14200, type: 'audio/ogg' },
    { path: '/vault/98_ATTACHMENTS/loam-ui/2026-12-12/memo.m4a', name: 'memo.m4a', size: 8192, type: 'audio/mp4' },
  ]
  morph(host, messageFiles(files))
  const chips = all(host, 'attachment-chip')
  assert.equal(chips.length, 2)
  assert.equal(all(host, 'message-image').length, 0)
  assert.equal(all(host, 'message-video').length, 0)
  assert.deepEqual(all(host, 'chip-name').map(n => n.textContent), ['voice.ogg', 'memo.m4a'])
  assert.deepEqual(all(host, 'chip-size').map(n => n.textContent), ['14 KB', '8 KB'])
})
