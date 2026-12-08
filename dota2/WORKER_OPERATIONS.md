# Dota2ty Telegram Worker — Operations Runbook

## Ownership model

There must be exactly one active Telegram Bot API `getUpdates` consumer for a bot token.

Supported ownership modes:

- `github-actions`: the five-minute Actions workflow owns polling. The persistent Render worker must not be running the bot poller.
- `render`: the Render Background Worker owns polling. GitHub Actions remains a data collector and must skip `getUpdates` and duplicate Telegram delivery.
- `worker` / `external`: aliases accepted by the collector for an explicitly managed external poller; use `render` for the supplied Render blueprint.

The Render process calls `_require_render_polling_owner()` before acquiring the lock. A Render process configured with `TELEGRAM_UPDATES_MODE=github-actions` exits rather than silently becoming a second poller.

## Process lock

`TelegramPollerLock` uses a non-blocking POSIX `flock` on:

```text
/app/data/runtime/telegram-poller.lock
```

The path is configurable through `TELEGRAM_POLL_LOCK_FILE`. The lock is acquired before Telegram startup calls (including `deleteWebhook`) and held for the lifetime of the poller. A second process sharing the same `DATA_DIR` fails fast with an explicit error. The OS releases the lock on process exit/crash.

This is a filesystem lock, not a distributed lease: it coordinates processes that share the same lock file and filesystem. It does not coordinate GitHub Actions with a Render host that has a separate disk. Cross-runtime exclusivity is enforced by the mutually exclusive `TELEGRAM_UPDATES_MODE` configuration and by keeping one Render worker instance.

## Safe handover: GitHub Actions → Render

1. In GitHub repository **Settings → Secrets and variables → Actions → Variables**, set `TELEGRAM_UPDATES_MODE=render`. This disables polling in the Actions collector. Do this before starting the Render poller to avoid overlapping consumers.
2. Deploy the Render Background Worker from `render.yaml`. Keep exactly one worker instance and attach its persistent disk at `/app/data`.
3. Configure the Render secrets `TELEGRAM_BOT_TOKEN`, `BOOTSTRAP_ADMIN_PHONE`, and `PANDASCORE_TOKEN` in Render's secret store. Do not copy secrets into Git or this runbook.
4. Wait for the worker process to become Live. Inspect logs for `Telegram long-polling bot started` and absence of the lock-owner or Telegram 409 conflict errors.
5. In Telegram, request `/status`. `Telegram worker` should become `FRESH` after a successful `getUpdates` response. `UNKNOWN` means no successful poll has yet been recorded; `STALE` means the last successful poll is older than the configured threshold (default 90 seconds).
6. Restart/redeploy the worker once while retaining the disk. After the next startup, `SQLite state recovery` should report `RECOVERED` and the boot counter should increase. `UNKNOWN_FIRST_BOOT` is expected only before a prior startup marker exists; repeated first-boot status indicates that state is not surviving process restarts.
7. Verify the Actions workflow logs show that the persistent worker owns Telegram polling and that the Actions collector skips Telegram updates and duplicate notifications.

The short handover gap between disabling Actions polling and starting Render is intentional. Telegram retains pending updates; this is safer than starting two consumers concurrently.

## Rollback: Render → GitHub Actions

1. Stop the Render worker first.
2. Confirm it is no longer polling.
3. Set the GitHub Actions variable `TELEGRAM_UPDATES_MODE=github-actions` (or remove it to use the workflow default).
4. Confirm a subsequent Actions run successfully polls updates and publishes its snapshot.

Do not switch the Actions variable to `github-actions` while the Render poller is still active.

## Durable state and update acknowledgement

- Render `DATA_DIR=/app/data/runtime` and `OUTPUT_DIR=/app/data/output` are both below the mounted persistent disk `/app/data`.
- SQLite is the canonical store for `telegram_update_offset`; the previous `telegram_offset.json` is read as a migration fallback and mirrored atomically after each acknowledged update.
- The encrypted GitHub Actions runtime-state artifact already includes `dota2.sqlite3`, so the Actions-owned mode carries the SQLite offset through normal artifact restore/save.
- The update offset advances only after the handler succeeds or a permanent, non-retryable handler failure is acknowledged. A retryable transport/HTTP failure leaves the failed update eligible for redelivery.
- The Telegram worker heartbeat is written only after a successful `getUpdates` response and after all returned updates are handled/acknowledged. Temporary polling failures do not refresh it.
- `/status` classifies Telegram heartbeat as `FRESH`, `STALE`, or `UNKNOWN` (default stale threshold 90 seconds), and the live-monitor process heartbeat separately (default 120 seconds).
- On SIGTERM/SIGINT, the worker signals the live-monitor thread to stop, waits up to 10 seconds for it, then exits. Render's configured shutdown grace is 60 seconds.

## Operational failure signals

- `Another Telegram polling process already owns this DATA_DIR lock`: two processes share the mounted lock; stop the unintended instance.
- Telegram HTTP 409 / terminated by other getUpdates request: there is another consumer using the same bot token, possibly on a different host/disk. Check the Actions variable and all running worker instances.
- Telegram heartbeat `STALE`: the process is not completing successful polls; inspect worker logs and Telegram API/network errors.
- Telegram heartbeat `UNKNOWN`: the worker has not completed a successful poll yet, or state has been reset.
- SQLite state recovery repeatedly `UNKNOWN_FIRST_BOOT`: the state database is not surviving worker restarts, or the worker is pointed at a different `DATA_DIR`.

## Verification boundary

The repository defines the worker, persistent-disk mount, lock, heartbeat, offset recovery and operational steps. A green CI run does not prove that the Render service is deployed, the disk is mounted, the GitHub Actions variable is set, or there is exactly one production poller. Those are production checks and must be confirmed from Render and GitHub settings after deployment.
