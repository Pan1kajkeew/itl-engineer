# Dota2ty Render schedule watchdog

## Runtime architecture

The existing Render background worker is the persistent Dota collector and the Telegram \`getUpdates\` owner when \`TELEGRAM_UPDATES_MODE=render\`. Its live worker performs a Dota snapshot every 300 seconds and saves it to the worker's persistent SQLite database through \`Store.save_snapshot()\`.

A watchdog thread runs inside that same Render worker. It does not collect Dota data and does not poll Telegram updates. Every 60 seconds it reads the latest persistent Render snapshot and the GitHub Actions workflow history:

- A Render snapshot no older than 660 seconds is considered fresh. That suppresses unnecessary Actions fallback runs even if GitHub's native schedule history is stale.
- A recent successful GitHub Actions schedule or approved fallback cycle also prevents another recovery dispatch.
- If both Render snapshot and successful Actions cycle are stale, and no workflow run is active or recent fallback attempt exists, the watchdog dispatches \`dota2-schedule-fallback\`.

The GitHub Actions workflow still has its native five-minute \`schedule\` trigger. It is also the recovery executor for the approved \`repository_dispatch\` event. When Render owns canonical snapshot publishing, ordinary Actions schedule runs do not overwrite the Render-published snapshot; the approved fallback dispatch is explicitly allowed to publish a recovery snapshot.

The watchdog is a separate thread, not a separate Render service or an external monitoring provider. It can detect a stalled Render snapshot loop while the worker process remains alive. It cannot dispatch while the entire Render service is offline; a truly independent external monitor would be needed for that failure mode.

## One-time Render setup

1. Sync the Blueprint from \`render.yaml\` in the existing Render workspace. This adds the watchdog secret variable to the existing \`dota2-intelligence-bot\` worker; it does not add a separate paid service.
2. Create a GitHub fine-grained personal access token restricted to this repository only.
3. Grant only **Actions: Read** and **Contents: Read and write**. Actions read is required to inspect workflow-run history; Contents write is required for \`POST /repos/{owner}/{repo}/dispatches\`.
4. Save the token in Render as `GITHUB_TOKEN`. This one repository-scoped token is shared by bridge publishing and the watchdog; grant Actions: Read and Contents: Read and write. The watchdog also accepts `DOTA2_SCHEDULER_GITHUB_TOKEN` as a preferred override. Never commit the token, place it in a public issue, or paste it into application logs.
5. Redeploy the existing Render worker and confirm its logs contain \`DOTA2 SCHEDULE WATCHDOG:\` records and no \`WATCHDOG DISABLED\` message.

GitHub Actions continues to use its built-in \`GITHUB_TOKEN\` for operations inside the workflow. The Render `GITHUB_TOKEN` is used by the worker for bridge publishing, workflow-history reads and fallback dispatch. GitHub Actions continues to use its own built-in `GITHUB_TOKEN`.

## Expected evidence

- Render collector healthy: \`action=healthy\`, \`reason=render_persistent_snapshot_fresh\`, with the current snapshot ID and age in the log.
- Native schedule healthy: a completed workflow run with \`event=schedule\`.
- Recovery used: \`action=dispatched\`, followed by a successful GitHub Actions run with \`event=repository_dispatch\`.
- Duplicate prevention: \`reason=collector_workflow_already_running_or_queued\` or \`reason=fallback_retry_cooldown\`.
- Telegram \`/status\` reports Actions cadence, local Render snapshot freshness, native schedule health, and fallback health separately.

A successful \`push\`, manual run, CI run, or watchdog dispatch request alone is not proof of a successful collector cycle. The fallback counts only after the collector finishes, the snapshot for that run is validated, and the finalizer writes the encrypted runtime state.

## Thresholds and persistence

- Render snapshot stale threshold: 660 seconds (two 300-second collection intervals plus 60 seconds allowance for collection duration).
- Successful GitHub Actions cycle stale threshold: 420 seconds.
- Fallback retry cooldown: 300 seconds.
- Watchdog check interval: 60 seconds.

The design reuses the already-running Render worker and its persistent disk, avoiding a second Render Cron Job. The watchdog thread itself is stateless; the Dota collector's SQLite snapshot history remains on the existing persistent Render disk. GitHub Actions runtime state continues to be stored as an encrypted artifact for subsequent runners.

If the token is not configured, the Render worker stays operational but logs that the watchdog is disabled. The system must remain reported as externally blocked until a real fallback dispatch and successful collector run are observed.


### Canonical bridge publication is the freshness signal

The watchdog does not treat a local SQLite snapshot alone as proof that the API/dashboard can read fresh data. The worker advances `render_worker_last_published_at_utc` and `render_worker_last_published_snapshot_id` only after the GitHub Contents API confirms that the exact snapshot ID was published to `chatgpt-bridge-inbox:bridge/latest.json`. A local collection followed by a failed bridge publish leaves the publication heartbeat unchanged and therefore cannot suppress the GitHub Actions fallback.
