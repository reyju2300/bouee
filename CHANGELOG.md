# Changelog

Versions follow [semantic versioning](https://semver.org/): a PATCH carries fixes only, a MINOR
carries new behaviour or a database migration. MAJOR has never been used — a breaking change would
have to be one.

Migrations run by themselves at start-up: installing a new version over the old database is the
normal upgrade path, and no manual step is involved.

## 1.15.0 — 2026-12-04

Per-person preferences, and the support team can be summoned by mail. Schema **v9**.

**Added**
- **Settings per person.** Language, whether the team's mail reaches you, and whether opening a case
  sends you an acknowledgement. An empty preference follows the instance; a choice never overrides
  another. The same page serves the team, whose only difference is that an acknowledgement makes no
  sense for them.
- **Mail to the support team.** One mail per case and per burst of unread replies, sent only to the
  people who asked for it and read that box. Writing counts as reading: replying to a case that was
  waiting does not summon you for your own reply.
- **The AI mention.** An agent's replies carry a permanent "AI agent" badge, plus a notice on its
  first reply. Both are drawn from the role stored in the database, never from the text.
- **Three more metrics.** The Prometheus exporter publishes `messages_auto_total` (opening
  acknowledgements and automatic closures, which `role="sav"` counted without saying so),
  `notifications_total{mode}` and `last_notification_seconds` — twelve metrics in all.

**Changed**
- Language choice moved from the header panel to Settings: one icon fewer, one place for everything.
- One blue button per page, with one destination: creating a case for a person, the team's inbox for
  the team.
- The historical `BOUEE_TOKEN` environment variable is now a **bootstrap** token: accepted only
  while no named token exists, refused as soon as one does, with no restart needed.
- An unknown preference key is refused instead of silently ignored.
- The header chrome lives in one place (`ui.js`) instead of being copied on every page.

**Fixed**
- The announcement quote, when answering an announcement, was assembled in a `textarea.value` and
  never translated.
- A page's CSS could hide a header icon the shared code believed visible: the envelope flickered on
  reload.

## 1.14.0 — 2026-12-01

**Added**
- Four languages, interface and mail: French, German, Italian, English. The interface is translated
  before it is painted, and the dictionary is cacheable.
- Polite form throughout (`vous`, `Sie`, `Lei`).
- A closed case stays in the person's list until the closing message has been read.
- A warning above the message field: never write a password or a key in clear.

**Changed**
- Published images moved to `ghcr.io`; documentation and links point to GitHub.
- The page title is centred; the settings page is fully translated, counters included.

## 1.13.0 — 2026-11-29

**Added**
- Photos in the thread: paperclip, paste or drag and drop, resized in the browser, EXIF stripped,
  4 MiB maximum. Schema **v8**.
- The photo hangs on the case's first message rather than on a second one.

**Changed**
- One shared header for the list, the settings and the support page.
- Published images, with the source build kept as an opt-in override.

**Fixed**
- The shared header resets button margins, so a page's own CSS can no longer shift it.

## 1.12.4 — 2026-11-27

**Fixed**
- The language switch.

**Changed**
- Screenshots refreshed; a three-command trial in the documentation.

## 1.12.3 — 2026-11-27

**Changed**
- Code audited, comments in English, documentation in four languages.

## 1.12.2 and earlier

The publication repository starts at 1.12.3; earlier versions lived outside it.
