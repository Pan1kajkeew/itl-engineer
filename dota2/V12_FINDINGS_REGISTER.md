# V12 Findings Register

| ID | Component | Severity | Finding | Evidence | Status |
|---|---|---|---|---|---|
| V12-F-001 | Workflow/CI | Medium | Push trigger omitted research/**; initial V12 bootstrap received no workflow run. | Bootstrap SHA 0bd488be998fe4ee7236a6d... | FIXED + VERIFIED by run #1305 |
| V12-F-002 | Workflow/CI | Medium | First trigger-fix commit escaped dashboard script regex incorrectly. | Run #1304: “Expected one inline dashboard script, got 0” | FIXED + VERIFIED by run #1305 |
| V12-F-003 | Restore Journal | Medium | Missing/corrupt backup coverage did not explicitly exercise runtime_file and SQLite sidecar participants. | Two role-matrix tests covering runtime_file, WAL and SHM, six subcases; run #1307 | FIXED + VERIFIED |

## V12-F-003 implementation
Added two role-matrix fault-injection tests covering:
- runtime_file backup missing and corrupted;
- SQLite -wal backup missing and corrupted;
- SQLite -shm backup missing and corrupted.

Each case interrupts a restore after install, corrupts or removes the selected backup, invokes recovery, and verifies fail-closed behavior, retained journal, and no false rollback success. This is a test-coverage improvement; no implementation defect has yet been proven.

| V12-F-004 | Manifest builder | Medium | Builder accepted truthy non-string or whitespace-only generation_id and non-string project_git_sha, producing manifests that the validator rejects. | Regression tests and exact-head run #1310 | FIXED + VERIFIED |

## V12-F-004 implementation
- Require generation_id to be a non-empty, non-whitespace string.
- Reject non-string project_git_sha when explicitly supplied; None remains the documented fallback to "unknown".
- Added two regression tests covering integer/boolean/blank generation IDs and non-string project SHA.
- This is a confirmed builder/validator contract mismatch; exact-head CI must pass before closing it.

| V12-F-005 | SQLite migrations | High | migrate_schema treated negative PRAGMA user_version as an older schema and silently migrated it to the current version instead of rejecting invalid metadata. | Regression test and exact-head run #1313 | FIXED + VERIFIED |

## V12-F-005 implementation
- Reject negative schema versions before any migration transaction or schema mutation.
- Added regression test proving user_version remains -1 and no application table is created.
- This is a confirmed fail-closed migration validation defect; exact-head CI must pass before closing.

| V12-F-006 | SQLite checkpoint backup | High | sqlite3.connect() creates a new empty database when the source path is missing and accepts a zero-byte file; the backup helper could therefore create an apparently valid empty checkpoint instead of failing closed. | Missing/empty source regression tests and exact-head run #1313 | FIXED + VERIFIED |

## V12-F-006 implementation
- Require the source path to be an existing regular file with non-zero size before opening it.
- Checks occur before the destination backup is deleted or replaced.
- Added tests for missing source (must not create a database) and zero-byte source (must preserve an existing destination backup).

| V12-F-007 | Historical JSON/GZIP integrity | Medium | Inventory parser used json.loads() and silently collapsed duplicate object keys, marking ambiguous JSON as parsed successfully. | Strict JSON/GZIP regression tests and exact-head run #1316 | FIXED + VERIFIED |

## V12-F-007 implementation
- Added strict JSON parsing that rejects duplicate keys at every nesting depth.
- Applied it to plain JSON and decompressed GZIP/JSON members.
- Added plain JSON and nested GZIP/JSON duplicate-key regression tests.
- GZIP CRC may pass while semantic JSON parsing fails; report both statuses independently.

| V12-F-008 | Historical manifest contract | Medium | Manifest builder accepted non-string/blank generation IDs and non-string project Git SHAs; manifest loader used a permissive JSON decoder that accepted duplicate keys. | Three regressions and exact-head run #1316 | FIXED + VERIFIED |

## V12-F-008 implementation
- Reject explicitly supplied generation IDs unless they are non-empty strings.
- Reject non-string project Git SHA values when explicitly supplied.
- Reuse strict duplicate-key JSON parsing when loading historical integrity manifests.
- Added three regressions for duplicate manifest keys, invalid generation IDs and invalid project SHA values.

| V12-F-009 | Runtime encryption tests | Medium | AES-GCM tamper and wrong-key tests used broad Exception assertions, so unrelated failures could satisfy the tests. | Exact InvalidTag/InvalidToken assertions and exact-head run #1318 | FIXED + VERIFIED |
| V12-F-010 | Production artifact compatibility | High | A real historical AES-GCM runtime artifact is not confirmed in inspected GitHub evidence; current accessible production artifact is Fernet. | V11_PRODUCTION_ARTIFACT_FORMAT_AUDIT.md | BLOCKED — external evidence unavailable under GitHub-only boundary |

| V12-F-011 | ZIP path validation | Medium | ZIP preflight accepted Windows drive-prefixed member names such as C:/path despite the checkpoint Manifest rejecting drive paths. | Regression test and exact-head run #1320 | FIXED + VERIFIED |

## V12-F-011 implementation
- Reject ASCII drive-letter prefixes before path segmentation.
- Added tests for absolute/drive-relative Windows paths, casefold and Unicode collisions, Unix special files, and encrypted-member flags.
- Existing symlink/traversal/directory tests remain in place.

| V12-F-012 | Collector execution deadline | High | HTTP client capped the initial urlopen timeout but used response.read() without checking the shared deadline; a slow/trickling body could be accepted after the collector deadline. | 13 deadline tests and exact-head run #1327 | FIXED + VERIFIED |

## V12-F-012 implementation
- Read HTTP response bodies in bounded chunks using read1() where available.
- Recalculate remaining monotonic budget before each socket read and cap socket timeout to that budget.
- Reject payloads that complete after the deadline instead of returning them as successful.
- Added a slow-streaming response regression test.

| V12-F-013 | OpenDota quota ledger | High | Quota ledger opened SQLite directly with a fixed 30-second busy timeout, bypassing canonical WAL/FULL/foreign-key connection policy and potentially blocking beyond collector deadline before HTTP request. | 17 quota tests, lock-wait integration test and exact-head run #1330; lock test accepts bounded fail-fast or deadline exhaustion | FIXED + VERIFIED |

## V12-F-013 implementation
- Quota ledger now uses canonical connect_sqlite policy and retains explicit autocommit transaction boundaries.
- authorize_request and finish_request accept a bounded timeout; get_json passes remaining collector budget.
- If the quota ledger lock wait exhausts the collector deadline, get_json returns DEADLINE_EXHAUSTED and does not issue the HTTP request.
- Added tests for canonical PRAGMAs and a real SQLite write-lock deadline integration scenario.

| V12-F-014 | Data normalization / Top-150 cache | Medium | Boolean values were accepted as Unix timestamps; malformed wins/losses could abort normalization; future-dated or malformed cached team rows could be treated as fresh or crash refresh. | Four regression tests and exact-head run #1333 | FIXED + VERIFIED |

## V12-F-014 implementation
- Reject bool as numeric timestamp.
- Normalize malformed/negative wins/losses to zero rather than aborting the whole directory.
- Validate cached team row structure and finite ratings before use.
- Compute cache age through age_seconds so materially future timestamps are not fresh cache hits.
- Added four regression tests.

| V12-F-015 | Series model input normalization | High | Python bool values were accepted as numeric IDs, MMR/player statistics, player positions and series_type; bool is an int subclass and could contaminate historical features or classify True as BO3. Infinite values could also raise uncaught OverflowError in integer conversions. | Three regressions and exact-head run #1336 | FIXED + VERIFIED |

## V12-F-015 implementation
- Reject bool from numeric feature, ID, best-of, position, lane-role and player-slot parsing.
- Catch OverflowError for hostile/non-finite integer conversions.
- Reject boolean start_time and series_id.
- Added three regression tests covering helper conversions, player identity/slot and BO format selection.

| V12-F-016 | Historical calibration ingestion | High | Normalizers accepted bool as match IDs/timestamps, deduplicate_matches could raise on malformed timestamps, and duplicate match IDs with conflicting team IDs were not rejected. | Four regression tests and exact-head run #1338 | FIXED + VERIFIED |

## V12-F-016 implementation
- Reject bool match IDs and timestamps in team/pro match normalizers.
- Catch malformed/non-finite start_time in deduplicate_matches rather than aborting the batch.
- Treat contradictory non-empty radiant/dire team IDs as match identity conflicts and drop those IDs.
- Enrich missing team IDs from a consistent duplicate source.
- Prevent boolean IDs/timestamps from being used as pagination cursors.
- Added four regression tests.

| V12-F-017 | Calibration metric integrity | High | _metrics silently truncated misaligned label/probability arrays via zip while dividing by full label count; invalid/non-finite probabilities and non-binary labels were not rejected, and bins=0 could divide by zero. | Three regression tests and exact-head run #1341 | FIXED + VERIFIED |

## V12-F-017 implementation
- Validate aligned labels/probability lengths before any metric calculation.
- Accept only binary labels (bool is permitted for actual win/loss labels).
- Reject boolean, non-finite and out-of-range probabilities.
- Require a positive integer bin count.
- Apply the same validated inputs to log-loss.
- Added three regression tests.

| V12-F-022 | Calibration report | Medium | Historical evaluation omitted ROC-AUC, precision, recall, F1 and confusion counts, limiting comparison beyond probabilistic loss and accuracy. | Focused metric tests and rerun on historical Actions artifact; exact-head CI pending | FIXED LOCALLY — CI pending |

## V12-F-022 implementation
- Added tie-aware ROC-AUC, threshold 0.5, precision, recall, F1 and confusion matrix to the existing validated metric function.
- ROC-AUC is `null` for a single-class evaluation set; tests cover ties and this undefined case.
- This is diagnostic completeness only; it does not change model fitting, gate thresholds or predictive performance.

| V12-F-023 | Forecast audit ledger | High | `INSERT OR REPLACE` could overwrite a previously persisted map prediction when the same `(map_id, captured_at_utc)` key was written again, destroying the original audit evidence. | Regression test confirms a conflicting retry raises and original probability remains; exact-head CI pending | FIXED LOCALLY — CI pending |

## V12-F-023 implementation
- Use insert-only conflict handling for the forecast observation key.
- Accept canonical-equivalent retries as idempotent and raise an explicit `ValueError` for different content.
- Regression verifies the first forecast remains the single auditable record after a conflicting write attempt.

## Workflow findings
- V12-F-001: added research/** to push branch filters; run #1305 proves trigger works.
- V12-F-002: restored the Python regex word-boundary expression to one backslash; run #1305 passed dashboard JavaScript validation.

## V12-F-012 — expanded implementation
- Promoted the bounded streaming reader to a shared helper.
- Applied it to OpenDota success responses, HTTP error bodies, PandaScore and GitHub scheduler-health responses.
- Added three additional streaming deadline tests for PandaScore, scheduler health and HTTP 429 error bodies.
- Await exact-head CI before locking Collector Deadlines.


| V12-F-018 | Live analytics telemetry | High | Live numeric parsing accepted non-finite floats; NaN/Infinity could raise during integer conversion or pass invalid delay data, while negative kill scores were not rejected. Malformed matches containers could also abort the poll. | Four focused regression methods; exact-head run #1344 (492 tests, 1 skip) | FIXED + VERIFIED |

## V12-F-018 implementation
- Live normalizer now rejects bool, NaN and ±Infinity when parsing game clock and source start time.
- Live engine numeric conversion requires finite numbers; invalid supplied source delay, negative delay and negative kill scores fail closed.
- Invalid payload/matches containers return an empty tracked-game list rather than raising.
- Candidate-only semantics remain: a confirmed live lean still has decision WAIT, no recommended team, and bet_allowed=false; no calibrated probability or betting action is emitted.
- Four focused regression methods cover non-finite telemetry, boolean/non-finite timestamp parsing, malformed payload containers and negative kill scores.

| V12-F-019 | Live output path safety | High | Untrusted match/fixture/game identifiers were interpolated directly into JSON filenames, allowing path separators and ../ segments to escape the intended output subdirectory. | Two path-safety tests; exact-head run #1345 (494 tests, 1 skip) | FIXED + VERIFIED |

## V12-F-019 implementation
- Added deterministic filename tokens using an allowlisted ASCII slug plus a SHA-256 suffix.
- Applied tokens to live checkpoint, prematch-series and prematch-map filenames.
- Added a traversal-shaped identifier regression and a filesystem test proving the resulting live checkpoint remains under OUTPUT_DIR/live.
- The raw identifier remains in the JSON payload for traceability; only the filesystem component is normalized.

| V12-F-020 | Prediction state cutoff | High | `build_walk_forward_features()` applied matches after `training_end` to `latest_team_state`, which is consumed by `predict_map_probability()`. A future-dated result changed Team A's rating/form/maps from 1497.833/0.5/6 to 1485.983/0.42857/7 despite the same training cutoff. | Deterministic reproduction and regression test; local test passes after filtering post-cutoff matches | FIXED — exact-head CI pending |

## V12-F-020 implementation
- Exclude matches after `training_end` before building timestamp groups and mutating Elo/form state. Historical warm-up matches at or before the cutoff remain available.
- Added a regression proving that adding a post-cutoff result changes neither training rows nor the latest inference state.
- The broader V12-011 feature correctness and deterministic inference audit remains open; this finding is not a full component lock.

| V12-F-021 | Series observation identity | High | `build_series_examples()` retained multiple persisted observations with the same `match_id`; the first-map lookup silently used the last row while all duplicates entered future player history. A conflicting duplicate produced a training example instead of failing closed. | Deterministic regression fails on the original code and passes after duplicate identity validation | FIXED — exact-head CI pending |

## V12-F-021 implementation
- Deduplicate equivalent observations by match ID and remove every copy when their series identity, timestamp, or model-relevant player evidence conflicts.
- Added `test_build_series_examples_rejects_conflicting_duplicate_match_observations`; conflicting rows are reported in the skipped-reason count and cannot enter examples or player history.
- V12-011 remains open pending exact-head CI and broader inference/feature review.