import assert from 'node:assert/strict'
import { mkdir, mkdtemp, readFile, rm } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import test from 'node:test'

import {
  findPreviewChrome,
  parseMode,
  parseWidth,
  renderVisualPreview,
  stripVisualFence,
} from '../src/visual-preview.js'

test('stripVisualFence strips outer visual fences and keeps inner body untouched', () => {
  const fenced = '```visual Monthly solar\n<svg viewBox="0 0 100 40"><rect width="80" height="20"/></svg>\n```'
  assert.equal(
    stripVisualFence(fenced),
    '<svg viewBox="0 0 100 40"><rect width="80" height="20"/></svg>',
  )
  const raw = '<svg viewBox="0 0 100 40"><circle cx="20" cy="20" r="10"/></svg>'
  assert.equal(stripVisualFence(raw), raw)
})

test('parseWidth and parseMode validate presets, ranges, and defaults', () => {
  assert.equal(parseWidth(''), 760)
  assert.equal(parseWidth('desktop'), 760)
  assert.equal(parseWidth('phone'), 390)
  assert.equal(parseWidth(390), 390)
  assert.equal(parseWidth(640), 640)
  assert.throws(() => parseWidth(100), /width must be/)
  assert.throws(() => parseWidth(9999), /width must be/)
  assert.equal(parseMode(''), '')
  assert.equal(parseMode('light'), 'light')
  assert.equal(parseMode('DARK'), 'dark')
  assert.throws(() => parseMode('sepia'), /mode must be/)
})

const CHROME = findPreviewChrome()

test('renderVisualPreview renders through real /visual-frame.html at 390 and 760 in light and dark', {
  skip: !CHROME && 'No headless Chromium available',
}, async () => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'loam-visual-preview-test-'))
  try {
    const sample = [
      '```visual Sample wave',
      '<figure>',
      '  <svg viewBox="0 0 420 120" role="img" aria-label="Sample curve">',
      '    <path d="M 10 60 C 110 10, 210 110, 410 60" fill="none" stroke="var(--signal-crema)" stroke-width="3" />',
      '    <text x="210" y="106" text-anchor="middle" fill="var(--paper-ink-2)">Wave</text>',
      '  </svg>',
      '</figure>',
      '<script>window.__xss = true</script>',
      '```',
    ].join('\n')

    const desktopOut = path.join(dir, 'desktop-light.png')
    const desktop = await renderVisualPreview({
      html: sample,
      width: 760,
      mode: 'light',
      theme: 'latte',
      outputPath: desktopOut,
      appUrl: null,
      chrome: CHROME,
    })
    assert.equal(desktop.ok, true)
    assert.equal(desktop.path, desktopOut)
    assert.equal(desktop.width, 760)
    assert.equal(desktop.column_width, 760)
    assert.equal(desktop.mode, 'light')
    assert.equal(desktop.theme, 'latte')
    assert.equal(desktop.source, 'local')
    assert.ok(desktop.height >= 80 && desktop.height < 300, `unexpected height ${desktop.height}`)
    const deskBuf = await readFile(desktopOut)
    assert.equal(deskBuf.readUInt32BE(0), 0x89504e47)

    const phoneOut = path.join(dir, 'phone-dark.png')
    const phone = await renderVisualPreview({
      html: sample,
      width: 'phone',
      mode: 'dark',
      theme: 'plain',
      outputPath: phoneOut,
      appUrl: null,
      chrome: CHROME,
    })
    assert.equal(phone.ok, true)
    assert.equal(phone.width, 390)
    assert.equal(phone.column_width, 362)
    assert.equal(phone.mode, 'dark')
    assert.equal(phone.theme, 'plain')
    assert.equal(phone.can_expand, true)
    const phoneBuf = await readFile(phoneOut)
    assert.equal(phoneBuf.readUInt32BE(0), 0x89504e47)

    await assert.rejects(
      () => renderVisualPreview({ html: '   ', appUrl: null, chrome: CHROME }),
      /empty/i,
    )
    await assert.rejects(
      () => renderVisualPreview({ html: '<p>hi</p>', theme: 'nonexistent-theme', appUrl: null, chrome: CHROME }),
      /Unknown theme/,
    )

    // Full Chromium binds $TMPDIR/org.chromium.Chromium.XXXXXX/SingletonSocket;
    // a deep TMPDIR (> 62 bytes) must still succeed without overflowing sun_path.
    const deepTmp = path.join(dir, 'nested-tmpdir-exceeding-unix-socket-sun-path-budget-for-chromium')
    await mkdir(deepTmp, { recursive: true })
    const prevTmp = process.env.TMPDIR
    process.env.TMPDIR = deepTmp
    try {
      const deep = await renderVisualPreview({
        html: '<svg viewBox="0 0 120 40"><rect width="100" height="24" fill="var(--signal-crema)"/></svg>',
        width: 760,
        mode: 'light',
        theme: 'latte',
        appUrl: null,
        chrome: CHROME,
      })
      assert.equal(deep.ok, true)
      assert.ok(deep.path.startsWith(deepTmp + path.sep))
      const deepBuf = await readFile(deep.path)
      assert.equal(deepBuf.readUInt32BE(0), 0x89504e47)
    } finally {
      if (prevTmp === undefined) delete process.env.TMPDIR
      else process.env.TMPDIR = prevTmp
    }
  } finally {
    await rm(dir, { recursive: true, force: true })
  }
})
