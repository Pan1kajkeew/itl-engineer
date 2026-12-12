# V12 Blocked Items

## Active blocked work
- **V12-005 — production backup format compatibility: BLOCKED.** The current accessible production runtime artifact inspected in GitHub evidence is Fernet. A real historical AES-GCM runtime artifact was not found or confirmed. AES-GCM implementation tests and Fernet-to-AES-GCM rewrap tests do not establish that a historical production artifact used AES-GCM.

## Evidence scope exclusions
- Full production/VDS filesystem inventory: OUT OF SCOPE under the GitHub-only operating boundary.
- Live production filesystem scan: not performed and not requested.
- Production-readonly-audit jobs on V12 runs #1344 and #1345: SKIPPED; never interpret SKIPPED as PASS.
- Any additional unavailable evidence must be recorded here with the exact source/action that was unavailable and the independent work that can continue.

## Independent work that may proceed
- Continue code-level compatibility tests, migration logic, and GitHub artifact inspection where the repository exposes immutable artifact metadata or content.
- Keep V12-005 BLOCKED until an actual historical AES-GCM artifact and its provenance are verifiable through approved GitHub evidence.
