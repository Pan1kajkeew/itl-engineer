# V12 Changelog

## 2026-12-12 — V12 bootstrap
- Confirmed V11 exact-head CI run #1303 success at SHA 157177bec2fffbb2ffb5d170e9c8f7cc1c074938.
- Created V12 working branch from that exact V11 head.
- Added engineering plan, board, quality-lock registry, findings register, test matrix, CI evidence, changelog, acceptance and blocked-items registers.
- Created Draft PR #114 against the V11 branch.
- No application code changed in bootstrap commit.

## 2026-12-12 — V12-F-001
- Confirmed V12 bootstrap SHA had no push workflow run because `research/**` was missing from push branch filters.
- Added `research/**` to the workflow push branches.
- Awaiting CI on the resulting exact V12 HEAD.
