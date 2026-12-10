# Dota2ty — OpenDota API Budget and Request Control

**Implementation branch:** `fix/dota2ty-p0-opendota-dedup-20261210`  
**Scope:** OpenDota requests issued through `dota2/providers/http.py`.  
**Status:** Implemented in code; production operation remains pending CI and deployed-run verification.

## Provider limits — official reference vs account-specific facts

The current OpenDota API documentation advertises a Free Tier of **50,000 calls/month** and **60 requests/minute**. See [OpenDota API documentation](https://opendota.apidocumentation.com/). The [OpenDota API change announcement](https://blog.opendota.com/2018/04/17/changes-to-the-api/) also documents the 50,000 monthly free allowance, but it is historical.

Dota2ty cannot inspect the owner's private OpenDota account tier or billing dashboard from the repository. Therefore:
- Published free-tier reference: 50,000/month and 60/minute.
- Actual account-specific limit: **UNKNOWN** until verified in the OpenDota account.
- Whether an API key is configured is not proof of a particular paid/free tier.
- Response headers such as `X-Rate-Limit-Remaining` are recorded by the existing HTTP metadata path when returned.

## Dota2ty internal safety budgets

These are configurable application guardrails, **not provider-imposed limits**:

| Setting | Default | Meaning |
|---|---:|---|
| `OPENDOTA_MONTHLY_BUDGET` | 45,000 | Maximum charged attempts in the calendar month |
| `OPENDOTA_DAILY_BUDGET` | 1,500 | Maximum charged attempts in the UTC day |
| `OPENDOTA_PER_MINUTE_BUDGET` | 55 | Conservative ceiling below the published free-tier 60/minute reference |
| `OPENDOTA_CRITICAL_RESERVE` | 3,000 | Monthly capacity protected from P1/P2 traffic |
| `OPENDOTA_RETRY_BUDGET` | 3,000 | Monthly retry-attempt ceiling |
| `OPENDOTA_MAX_RETRIES` | 3 | Maximum retries after the initial request; at most 4 attempts total |
| `OPENDOTA_ENDPOINT_BUDGET` | `{}` | Optional per-endpoint monthly caps, JSON object |
| `OPENDOTA_REQUEST_PRIORITY` | `{}` | Optional endpoint-prefix priority overrides, JSON object |

A budget value of zero disables that specific ceiling. Do not set a ceiling to zero in production unless the owner explicitly intends to disable it.

### Priority defaults

- **P0:** `/proMatches`, `/live`.
- **P1:** `/matches/{match_id}`, `/teams`.
- **P2:** all other OpenDota endpoints.

When the monthly limit is reached, every priority is blocked. Before that point, P1/P2 are blocked when remaining monthly capacity reaches the protected reserve; P0 may consume the reserve. Daily and per-minute ceilings apply to all priorities to avoid upstream throttling.

## Request ledger and storage

All ledger rows are stored in the existing `dota2.sqlite3` database, table `provider_request_ledger`. No second database is created.

Each physical HTTP attempt records:
- provider and URL path (query string/API key excluded);
- UTC timestamp and HTTP method;
- HTTP status and normalized response status;
- priority, duration and retry index;
- cache-hit flag and whether internal budget was reserved;
- error category and match ID where applicable.

Indexes cover timestamp, provider/time and endpoint/time. A reservation is written transactionally before the network call (`BEGIN IMMEDIATE`) so concurrent runners cannot overspend the same configured budget. A process killed between reservation and completion leaves a charged `PENDING` row: this is intentionally conservative and must be treated as an uncertain attempt, not silently refunded.

The `charged` flag means **reserved against Dota2ty's internal budget**. It does not claim that OpenDota billed the request. The API key and query string are never stored in the ledger.

Cache-hit events are recorded for the existing 12-hour OpenDota Teams directory cache. Each cache hit represents one avoided `/teams` HTTP call for that collector cycle. Other cache layers contribute only when explicitly instrumented; savings are measured from cache-hit rows, not extrapolated.

## Retry behavior

The shared HTTP client now owns OpenDota retries, preventing nested retry loops:
- HTTP 429;
- all HTTP 5xx responses, including 521;
- timeout and connection errors.
- Honors `Retry-After` in seconds or HTTP-date form.
- Otherwise uses bounded exponential backoff with jitter.
- Retry count is bounded by `OPENDOTA_MAX_RETRIES` and the independent retry budget.

Every physical retry is a separately reserved and logged request. Invalid JSON/response shape is not retried as a transport failure. Match-detail deduplication remains in PR #103 and is complementary: deduplication prevents avoidable operations; the quota manager guards every request that reaches the shared HTTP client.

## Reporting

The collector publishes the report in:
- `snapshot.provider_budgets.OpenDota`;
- `snapshot.source_health.OpenDotaRequestBudget`.

The report includes observed hour/day/week/month request counts, blocked requests, errors, retries, endpoint usage, internal budget remaining and a month-end projection. When no ledger history exists, counters are `null` and status is `UNKNOWN`, not fabricated zeros.

## Validation still required

- CI on the PR head: unit suite, compile, Dashboard JavaScript validation and container build.
- Verify SQLite ledger integrity after multiple collector cycles.
- Verify request counts against OpenDota response headers and a real production snapshot.
- Verify the account-specific quota in the owner's OpenDota account.
- Verify that runtime-state checkpoint/restore preserves the new ledger table.
- Review actual request mix and tune internal budgets only from observed usage.

No paid service, bookmaker input, second database, scheduler or Telegram poller is introduced.
