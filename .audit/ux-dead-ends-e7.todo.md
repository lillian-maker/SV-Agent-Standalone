# E7 Task Inbox dead ends (Bug fix playbook)

Playbook steps (bug-fix.md) verbatim:

1. Reproduce it yourself on the matching surface via the driver skill.
   skip: parent supplied verified findings (v1 draft cards actionless ~L194-208, invalid banner ~L178-182); repro surface here is the jsdom test run.
2. Binary-search the cause. Form the candidate hypotheses, then rule them out until one survives.
   done: read browserTaskDrafts.ts (v1: read-only, no removal API), browserNewTaskDrafts.ts (v2: save+read only, no cleanup API), NewTaskPage.tsx (loads drafts only from the v2 store). Cause confirmed: v1 store is legacy read-only; no state-module removal/cleanup function exists in either module.
3. Plan the fix. If it crosses a function boundary, architect first.
   no boundary crossing: page label + disabled action + CSS only. No new server calls; no sessionStorage access beyond existing state-module readers.
4. Verify on the same surface.
   done: vitest 6 passed (6) including new legacy-card test; typecheck clean for my files (2 errors in concurrent unit's untracked operationRecovery.test.ts, not mine).
5. Stage the commits so the failing repro lands before the fix in git history.
   skip: parent forbids commits.
6. Run Opening a PR.
   skip: parent forbids commits/PRs.

Task-specific:
- [x] v1 card: label 旧版草稿，无法继续编辑 + disabled 清除草稿 with explanatory title (fallback authorized by parent; no removal API exists).
- [x] invalid-draft banner: reported missing cleanup API; keys not touched ad hoc; banner action not shipped (parent authorized disabled-action fallback only for v1).
- [x] extend task-inbox.test.tsx for shipped paths only (v1 card action renders).
- [x] keep red contracts green: error shows dashes, empty list shows zeros.
