# Plugin app-page contract (`/loam-app.css`, `/loam-app.js`, `window.loam`)

Real Chromium proof (`test/app-page-browser.mjs`) of a throwaway app served at
`/x/field-notes/` under a strict CSP (`default-src 'self'; script-src 'self';
style-src 'self'; font-src 'self' data:; frame-ancestors 'self'`) using only
the documented contract — zero fallback colours, zero hard-coded Loam routes,
and no per-plugin `page/main.js` bridge.

## Theme matrix inside Apps (phone 390 × 844 and desktop 1440 × 900)

| View | Latte & Newspaper | Foundry |
| --- | --- | --- |
| 390 light | [Latte 390 light](apps-latte-390-light.png) | [Foundry 390 light](apps-foundry-390-light.png) |
| 390 dark | [Latte 390 dark](apps-latte-390-dark.png) | [Foundry 390 dark](apps-foundry-390-dark.png) |
| 1440 light | [Latte 1440 light](apps-latte-1440-light.png) | [Foundry 1440 light](apps-foundry-1440-light.png) |
| 1440 dark | [Latte 1440 dark](apps-latte-1440-dark.png) | [Foundry 1440 dark](apps-foundry-1440-dark.png) |

## Open verbs from inside the Apps frame

| Action | Phone 390 | Desktop 1440 (beside app in side panel) |
| --- | --- | --- |
| `loam.open({ file, heading })` | [Phone Files](framed-open-file-390.png) | [Desktop side Files](framed-open-file-1440.png) |
| `loam.open({ thread })` | [Phone Thread](framed-open-thread-390.png) | [Desktop side Thread](framed-open-thread-1440.png) |

Also verified by `test/app-page-browser.mjs`:
- Live theme switch while open (`latte` light → `foundry` dark via Settings › Appearance) updates tokens, display font (`Big Shoulders Display`), radii (`8px` pill), `color-scheme`, and `loam.onTheme` callbacks without reloading the iframe.
- Declarative `<a href="${loam.href({ file })}">` inside Apps routes smoothly through Loam without hitting `frame-ancestors 'none'`.
- Missing file (`loam.open({ file: 'Notes/does-not-exist.md' })`) renders Files' calm 404 screen.
- `loam.draft({ agent, text })` opens an unsent pre-filled draft in Chats (both framed and standalone).
- Direct standalone open at `/x/field-notes/` sets `loam.framed === false`, `data-loam-frame="standalone"`, `<meta name="theme-color">`, refreshes theme on `focus`, and navigates cleanly on `loam.open({ file })`, `loam.open({ thread })`, and `loam.draft(...)`.

Run `node test/app-page-browser.mjs` with `LOAM_PLAYWRIGHT` and `LOAM_CHROME` set.
