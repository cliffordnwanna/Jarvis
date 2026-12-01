# Frontend audit and proposal (AUDIT + PROPOSAL ONLY: no frontend code was changed, except one bug fix noted in section 1)

⚠️ DEGRADED critique: single-context. The design-skill critique normally runs two isolated sub-agents and a bundled detector; neither was used (no agents were spawned,
and the detector's launcher downloads a binary that this task does not need). The measured evidence below (a scripted browser audit and Lighthouse) stands in for the
detector. There is no PRODUCT.md or DESIGN.md in the repo, so the review is based on the code and screenshots. Nothing was persisted to `.impeccable/`.

## 0. How this was measured (and what it cannot show)
- **Scripted audit** (`frontend/audit/`, run by hand, results ignored by git): a PRODUCTION build served locally with the API mocked, on three viewports (desktop 1280x800,
  iPhone 13 portrait, iPhone 13 landscape), every route, every control inventoried, every home-screen control clicked, and the phone run again under CPU 4x + Slow-4G throttle.
- **Lighthouse 12** on the live `/login` page, mobile and desktop, real network.
- The app's service worker bypasses request mocks, so it was blocked for the functional runs (it is examined separately in 2.7).
- **Cannot be shown from here:** the authenticated home screen under Lighthouse (needs a login), real-device keyboard/safe-area behaviour, iOS `audio/mp4`, the installed-PWA
  mic permission, real INP (lab "event" timings are floor-limited at 16 ms with mocks), and real API latency. Those need your phone (section 5).

## 1. What exists
Real screens: `/` (chat; one 1,068-line `page.tsx`), `/login` (Supabase Auth UI), `/onboarding`. Six routes are "Coming in Phase 2" stubs: `/calendar`, `/goals`, `/people`,
`/people/new`, `/people/[id]`, `/settings`. They are 10-line placeholders with no controls (a recruiter opening one sees an unfinished product).
`public/sw.js` is a pass-through (`respondWith(fetch(request))` for everything): **no caching, no offline, no push**. The viewport tag sets `maximum-scale=1, user-scalable=no`.
**Bug found by the audit and fixed:** read-aloud raised an unhandled `Error: audio` when playback failed; fixed with a regression test (WIP 42).

## 2. Evidence
### 2.1 Home screen controls, iPhone viewport (10 interactive elements, all under 44 px)
| Control | Size | Note |
|---|---|---|
| Conversations (icon) | 28x28 | icon only |
| New | 54x24 | |
| Sync | 45x24 | cryptic label, no feedback on click |
| Nudges (bell) | 28x28 | icon only |
| Read this reply aloud | 22x22 | smallest target on the screen |
| Message textarea | 248x38 | |
| Dictate | 34x34 | |
| Live voice | 32x32 | text label hidden on phone, so it is an unlabelled icon |
| Send | 34x34 | **no accessible name** |
| "Send dictated messages immediately" checkbox | 13x13 | permanent clutter under the composer |
Desktop is the same list. No horizontal overflow on any viewport; no input under 16 px (so no iOS focus-zoom).

### 2.2 Performance
| Measurement | Result |
|---|---|
| Production build, local, phone, no throttle | FCP 48 ms, LCP 128 ms, CLS 0 |
| Same, Slow 4G + 4x CPU | FCP/LCP 588 ms, CLS 0.051, one 59 ms long task |
| Typing 11 characters (phone, throttled) | 397 ms (110 ms of that is the script's own key delay) |
| **Live `/login`, mobile Lighthouse** | performance 92, accessibility **88**, best-practices 96, SEO 100; FCP 0.9 s, LCP 1.2 s, TBT 160 ms, **CLS 0.143 (poor)**, TTI 2.0 s |
| Live `/login`, desktop Lighthouse | performance 98, accessibility **88**; LCP 0.7 s, TBT 0 ms, CLS 0.016 |
The app shell is light. The risks are layout shift, accessibility and robustness, not raw speed.

### 2.3 Accessibility (Lighthouse + audit)
- `user-scalable=no` / `maximum-scale=1`: blocks pinch-zoom (fails WCAG 1.4.4). Flagged on both runs.
- **Contrast:** secondary text `#6b7280` on `#111827` = **3.66:1**; Auth UI grey `#808080` on `#111827` = 4.49:1; white on the `#3b82f6` button = **3.67:1**. AA needs 4.5:1.
- The Send button, and the icon-only Conversations / Nudges / Live voice buttons on phone, rely on `title` or have no name.
- Login tap targets: buttons 43 px tall, links 20 px tall.

### 2.4 Layout shift on login (mobile CLS 0.143)
Two shifts of about 0.07 each on `div.w-full`: the Supabase Auth UI mounts after hydration and pushes the card down.

### 2.5 Console and network
Live `/login`: one console error, `GET /favicon.ico` returns 404. Local runs: no console errors, no page errors, no failed requests (apart from the audit's own mock artifacts).

### 2.6 Click-through (8 controls, desktop and phone)
Conversations, New, Nudges, Dictate and Live voice all change the page; **Sync has no visible effect** (no success or failure feedback); Read aloud fired the (now fixed) error;
the send button is disabled on an empty composer (correct).

### 2.7 Robustness
Offline reload on the phone viewport: the browser's own error page (`ERR_INTERNET_DISCONNECTED`). The service worker adds latency to every request and no benefit.

## 3. Design critique (Operate mode: a tool used daily, mostly on an iPhone)
**Design specificity:** the chat screen is a competent dark ChatGPT-shaped layout. It could belong to any assistant. What is specific to JARVIS (it knows where you are, the weather, nudges)
is a thin status strip; the product's promise ("proactive, knows your world") is not what the eye lands on. **Overall:** clean and fast, structurally sound, but unfinished at the edges.

**Heuristic scores (0-4; honest):**
| # | Heuristic | Score | Key issue |
|---|---|---|---|
| 1 | Visibility of system status | 2 | streaming cursor and read-aloud spinner exist; Sync gives no feedback; no connection or offline indicator |
| 2 | Match with the real world | 3 | plain language; "Sync" and the glyph are cryptic |
| 3 | User control and freedom | 2 | no visible stop-generating button; no retry or edit |
| 4 | Consistency | 2 | three accents (indigo bubble, blue Sync, purple send); mic and live-voice icons look alike; label shown on desktop, hidden on phone |
| 5 | Error prevention | 3 | send disabled when empty; dictation reviews before sending by default |
| 6 | Recognition over recall | 2 | five icon-only controls on phone |
| 7 | Flexibility and efficiency | 2 | Enter to send, Space for push-to-talk; little else |
| 8 | Aesthetic and minimalism | 3 | clean; the always-visible checkbox row and the status strip add noise |
| 9 | Error recovery | 2 | the composer is cleared on send, so a failed send loses the typed text; no retry button |
| 10 | Help and documentation | 1 | no help; six nav targets are dead stubs |
| **Total** | | **22/40** | **Acceptable: significant improvements needed before users are happy** |

**Personas:** *Casey (one-handed phone):* "New", "Sync" and the bell sit top-right, the hardest reach on a large phone; every target is under 44 px; the failed-send path loses text. *Sam (screen reader, zoom):* cannot zoom,
cannot reach Send by name, contrast fails AA on secondary text. *Jordan (first visit):* two near-identical microphone-like icons, an unexplained "Sync", empty state with no example prompts.

## 4. Ranked proposal (each with before and after). NOTHING implemented until approved
| # | Sev | Fix | Before | After (target) |
|---|---|---|---|---|
| 1 | P1 | **44 px touch targets and real names on phone.** Padding, not bigger icons. Add `aria-label` to Send. Give Live voice a visible label (or a distinct icon) and group dictate + live voice. | 10/10 controls under 44 px; Send unnamed | 0 under 44 px on the main screens; every control named |
| 2 | P1 | **Accessibility basics.** Remove `user-scalable=no` / `maximum-scale`; raise secondary text to about `#9ca3af` (about 7:1 on `#111827`); use `#2563eb` (about 5.2:1 with white) for primary buttons; theme the Auth UI text colour. | a11y 88; contrast 3.66 and 3.67 | a11y 95+; all text at least 4.5:1; pinch-zoom works |
| 3 | P1 | **Failure and recovery.** Restore the draft when a send fails; add Retry; add a Stop button while a reply streams; show an offline banner. | typed text lost on failure; no stop | failed sends are recoverable in one tap |
| 4 | P2 | **Login layout shift and favicon.** Reserve the card's height (skeleton) until the Auth UI mounts; add `favicon.ico`. | CLS 0.143; 404 | CLS under 0.1; no console error |
| 5 | P2 | **Move the "send dictated messages" checkbox** out of the composer into settings (or a long-press on the mic), and give Sync visible feedback ("Location updated"). | 13x13 permanent control; silent Sync | cleaner composer; confirmed actions |
| 6 | P2 | **Desktop column.** Centre the conversation in a roughly 720 px column; larger type. | full-width lines up to 1,280 px | readable measure |
| 7 | P2 | **Service worker.** Cache the app shell for an offline screen, or remove the pass-through worker. It is the prerequisite for web push (reminders). | adds latency, no offline | offline shell; ready for push |
| 8 | P3 | **Stub routes.** Hide or remove the six "Coming in Phase 2" routes until built (they are reachable by URL and look unfinished to a visitor). | six dead pages | none |
| 9 | P3 | **Split `page.tsx`** (1,068 lines) into components: lowers hydration cost and makes the above safe to change. | one file | chat, composer, header, status strip, conversation list |

**Targets** (general web standards, not measured on your app): INP about 200 ms and LCP about 2.5 s on a mid-range phone over 4G; replies stream with no layout jump; touch targets at least 44 px;
safe-area and keyboard handled. Measured today: LCP 1.2 s on the live login page (meets the LCP target); TBT 160 ms; INP not measurable from here.

## 4b. IMPLEMENTED (owner approved all P1 and P2; items 1-7; P3 items 8 and 9 deliberately left out)
Re-measured with the same audit on a fresh production build (local, mocked API):
| Measure | Before | After |
|---|---|---|
| Home controls under 44 px (phone) | 10 of 10 | **0 of 9** (all three viewports) |
| Unnamed controls | 1 (Send) | **0** |
| Console or page errors on the click-through | 1 page error (read-aloud) | **0** |
| Login layout shift (local) | n/a (live Lighthouse 0.143) | **0** |
| Login tap targets under 44 px | 4 | **0** |
| Viewport tags | 2, with zoom blocked | **1, zoom allowed** |
| Palette contrast | 3.66:1 and 3.67:1 | white on accent **6.29:1**, muted **7.3-7.7:1**, login text **6.99:1**, login button **5.17:1** |
| Offline reload | browser error page | **offline page** (real service worker, tested) |
Also changed: a failed send rolls back the bubbles, returns the typed text and offers **Retry**; a **Stop** button replaces Send while a reply streams; an **offline banner**;
Sync became "Locate" with visible feedback; the dictation checkbox moved into the conversations panel (a 44 px row); the conversation sits in a 768 px column on desktop;
`favicon` 404 fixed; **the clock and greeting now use the user's own timezone** (they were hardcoded to one city, as was a banner naming it); the service worker no longer relays every
request (it caches only immutable build files and the offline page, and never touches the API).
**Live Lighthouse on the deployed `/login`, after the release** (mobile = median of 3 runs; run-to-run variation was large, performance 85 to 99, so single runs mislead):
| | Before (1 run) | After |
|---|---|---|
| Mobile performance / accessibility / best-practices / SEO | 92 / 88 / 96 / 100 | **99 / 100 / 100 / 100** |
| Mobile FCP / LCP / TBT | 0.9 s / 1.2 s / 160 ms | 1.0 s / 1.7 s / 81 ms |
| Mobile layout shift | **0.143** | **0.000** |
| Desktop performance / accessibility / best-practices / SEO | 98 / 88 / 96 / 100 | **100 / 100 / 100 / 100** |
LCP moved from 1.2 s to 1.7 s (median; individual runs 1.3 to 2.1 s): inside the 2.5 s target but not better than before.
Two corrections were needed on the way, both caught by measuring the LIVE page rather than trusting local tests:
1. A skeleton gated on a "mounted" flag removed the shift but delayed first paint (median LCP 2.2 s). Removed.
2. Reserving 27 rem for the sign-in form was too small: on the live page its real height is **481 px (30.06 rem)**, so the card still shifted (CLS 0.138). Now 30.5 rem, with a test that fails if the form outgrows the space.
Still open: real-device checks (section 6) and the P3 items. Observed: under the Slow-4G + 4x-CPU
throttle the home LCP moved from 0.59 s to 1.5 s between the two audit runs; both are inside the 2.5 s target and the cause was not investigated.
Tests added: `ux-browser.spec.mjs` (11 Chromium tests), `contrast.test.mjs`, plus the earlier read-aloud tests.

## 5. Coverage to add to CI (as part of the proposal)
1. **Every-control test** (Playwright, desktop and iPhone viewports): each interactive element has an accessible name; on phone each is at least 44x44 (start with today's list as a ratchet that may only shrink);
   no console or page errors; clicking each control has a defined outcome.
2. **Automated accessibility scan** with axe on each real screen (proposed library: `@axe-core/playwright`, to be verified before adding).
3. **Lighthouse budget** on `/login` in CI (performance 90+, accessibility 95+, CLS under 0.1).
4. **Failure-path tests:** a failed send restores the draft; offline shows the banner; stop cancels a stream.

## 6. Your device checks (only a real phone can show these)
Install the PWA to the Home Screen; the keyboard does not cover the composer (the viewport tag sets `interactive-widget=resizes-content`); rotate the screen; throttle to 4G and try airplane mode;
the first load after idle; Safari `audio/mp4` dictation and the PWA mic permission; hold-to-talk. Report each as pass or fail with the device and time.

## 7. Questions to consider
What would a confident, JARVIS-specific chat screen look like: one where the world strip (where you are, what is next, what needs attention) is the first thing you see, and the chat is the way in?
