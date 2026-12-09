# Scheduler watchdog — archived Render design

This document describes a former Render-hosted watchdog design. It is **not part of the production architecture** and must not be used as an operational setup guide.

## Current production ownership

- GitHub Actions is the only collector and scheduler owner.
- The five-minute workflow self-dispatches the next cycle and keeps one concurrency group.
- Encrypted runtime SQLite state is restored from and saved to GitHub Actions artifacts.
- The same workflow owns Telegram getUpdates polling and snapshot/API publication.
- The Dashboard is static GitHub Pages; the read-only API is versioned JSON in `chatgpt-bridge-inbox:bridge/api/v1/`.

No Render service, Render secret, Render watchdog, or `TELEGRAM_UPDATES_MODE=render` variable is required. The collector workflow explicitly sets `TELEGRAM_UPDATES_MODE=github-actions`, so a stale repository variable cannot disable the only Telegram poller.

## Acceptance evidence

Use issue #44 and the latest collector workflow run to verify cadence, matching snapshot IDs, encrypted artifact persistence, API publication, and Telegram status. A successful CI run alone is not runtime evidence. Free GitHub Actions remains best-effort and does not provide a 24/7 SLA or continuous sub-minute live polling.
