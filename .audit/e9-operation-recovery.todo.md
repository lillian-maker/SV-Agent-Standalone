# E9 operation-recovery storage hardening (poteto delegate)

Playbook: bug-fix (parent already ran steps 1-3; findings verified and scoped).

- [x] 1. Reproduce on matching surface — parent verified; my repro was the red run: 5 failed | 13 passed.
- [x] 2. Binary-search the cause — done by parent; three root causes verified.
- [x] 3. Plan the fix — scope fixed by parent; design below.
- [x] 4. Verify on same surface: new file 18/18 green, products+generation 22/22 green, my files typecheck clean.
- [x] 5. Failing test first (tdd cadence): red run 5 failed | 13 passed, then fix, green 18 passed.
- skip: 5-commit staging — NO commits allowed in this batch; parent owns git history.
- skip: 6. Opening a PR — parent owns PRs.

## Task todos

- [x] Write apps/web/src/features/__tests__/operationRecovery.test.ts (red run first).
- [x] writeRecords + readRecords: fail-soft try/catch, never throw from recovery layer.
- [x] Eviction: accepted oldest-first, then oldest unknown/recovering only if still over capacity.
- [x] findUnknownOperation: optional digest param; match only when digests equal; omitted = legacy.
- [x] Run new test file, products.test.tsx + generation.test.tsx, typecheck. Report real output.

## Notes

- Finding beyond parent scope: readRecords also let getItem throws propagate; same-class
  fail-soft boundary, fixed with the same guard (test "treats unreadable storage as empty").
- Callers (NewProductPage, GenerateScriptPage) call findUnknownOperation without a digest;
  they lack the digest value since fingerprint() is private. Follow-up: export a
  computeRequestDigest helper and have callers pass digests.
