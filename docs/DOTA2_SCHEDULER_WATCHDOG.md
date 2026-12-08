# Dota2ty Render schedule watchdog

## Purpose

GitHub Actions remains the primary five-minute collector trigger. The existing Render background worker runs a small watchdog thread as an independent recovery path. It does not collect Dota data and does not poll Telegram updates.

The Render background worker already performs a Dota snapshot every 300 seconds and saves it in its own persistent SQLite database. Every 60 seconds the watchdog reads the persisted timestamp and ID of the latest snapshot that was successfully published to the canonical bridge, then reads the workflow's native \`schedule\` and approved \`repository_dispatch\` run histories. Only a confirmed successful bridge publication advances Render's external freshness heartbeat. A local snapshot whose bridge publication failed does not suppress fallback runs, even when the local SQLite timestamp is fresh. Only when the Render snapshot is older than 660 seconds and there is no recent successful Actions cycle, no active run, and no recent fallback attempt does it dispatch \`dota2-schedule-fallback\`.

The workflow concurrency group prevents parallel collector execution. The watchdog also checks for queued/in-progress runs and applies a 300-second retry cooldown after a fallback attempt.

## One-time Render setup

1. Sync the Blueprint from \`render.yaml\` in the existing Render workspace. This adds one secret environment variable to the existing \`dota2-intelligence-bot\` worker; it does not add a separate paid service.
2. Create a GitHub fine-grained personal access token restricted to this repository only.
3. Grant only **Actions: Read** and **Contents: Read and write**. GitHub documents this permission for the \`POST /repos/{owner}/{repo}/dispatches\` endpoint.
4. Save the token in Render as `GITHUB_TOKEN`. This one repository-scoped token is shared by bridge publishing and the watchdog; grant Actions: Read and Contents: Read and write. The watchdog accepts `GITHUB_TOKEN` as its fallback. Never commit it, place it in a public issue, or paste it into application logs.
5. Redeploy the existing Render worker and confirm its logs contain \`DOTA2 SCHEDULE WATCHDOG:\` records and no \`WATCHDOG DISABLED\` message.

The watchdog's token is used only by the Render worker. GitHub Actions continues to use its built-in \`GITHUB_TOKEN\`.

## Expected evidence

- Render collector healthy: \`action=healthy\`, \`reason=render_persistent_snapshot_fresh\`, with the last successfully published snapshot ID and age in the log.
- Native healthy cadence: \`action=healthy\`, \`last_successful_run_event=schedule\`.
- Recovery used: \`action=dispatched\`, followed by a GitHub Actions run with \`event=repository_dispatch\`.
- Duplicate prevention: \`reason=collector_workflow_already_running_or_queued\` or \`reason=fallback_retry_cooldown\`.
- Telegram \`/status\` reports Actions cadence, local Render snapshot freshness, native schedule health, and fallback health separately.

A successful \`push\`, manual run, CI run, or watchdog dispatch request alone is not proof of a successful collector cycle. The fallback counts only after the collector and snapshot publish steps succeed and the finalizer writes the encrypted runtime state.

## Cost and state

The design reuses the already-running Render worker, so it avoids provisioning a second Render Cron Job. The watchdog itself is stateless and requires no Render persistent disk. Runtime SQLite/state remains in the existing encrypted GitHub Actions artifact path.

If the token is not configured, the Render worker stays operational but logs that the watchdog is disabled. The system must remain reported as externally blocked until a real fallback dispatch and successful collector run are observed.
