# Task splitting (`orchestrate.py plan`) design

Part 3 of the cost-efficiency work. Part 1 (subscription-first routing) shipped in PR #13; part 2
(the `orchestrate.py step` runner) is merged on `main`. This part builds on the runner.

## Intent

The owner's goal: break work into tasks, run each on the cheapest model and effort that does it
well, subscriptions first, Codex and OpenRouter where they fit, with no loss of quality.

Today the architect (critical work, complex work with an unclear design, supercritical work, and
every complex-and-up `/smart-task` run) returns a plan as text, and one implementer does the whole
plan at the task's tier. A critical task with an easy half pays critical prices for the easy half.
Part 3 makes the architect return a task list instead; each task gets its own tier and route, and
one review at the overall tier checks the whole change.

## Goals

- The architect returns a structured task list when splitting helps; each task carries a goal, a
  tier, an optional task type, files, dependencies and an acceptance check.
- Each task is routed and run on its own (own task id, route, model, effort, engine, fallbacks).
- One review at the end, at the overall task's tier, over the whole change, by a reviewer at least
  as capable as every model that wrote code (the existing reviewer rule with one
  `--implementation-model` per model).
- The plan state lives on disk, survives a compaction of the session, and is shared by the session
  and `/smart-task`.
- The session sees the task list and one short line per task, never raw output.

## Non-goals

- Running tasks at the same time (the owner chose one after another, in dependency order).
- A review per task (the owner chose one review at the end).
- Splitting when the architect does not run: no extra paid planning call is ever added.
- Turning Superpowers plans (SKILL.md step 9) into `plan` files; they keep their own flow.
- Re-tiering single tasks mid-run (the whole task's re-tier rule stays as it is).
- Changing routing rows, capability scores or quotas.

## Anti-goals

- Quality loss: a task rated lower than its real risk, or a cheaper model's mistake that nothing
  catches.
- A split that costs more than it saves (extra calls for work one implementer would do in one go).
- OpenRouter spending without a yes, including through a sub-task.
- Losing work or a decision: a failed task, a paused run, a finding.

## Approaches considered

Settled with the owner, in order:

1. **Order:** one task after another in dependency order (chosen); at the same time in one working
   copy (rejected: tasks clash on undeclared files, test results mix); at the same time in separate
   git worktrees (rejected: merge conflicts, about twice the build).
2. **Tiers and review:** tasks may go below the overall tier, down to `standard`, with one review at
   the overall tier at the end (chosen); a review per task at its own tier (rejected: one review per
   task, nothing checks how the parts fit); never below the overall tier (rejected: the saving
   mostly disappears).
3. **Who walks the list** (Claude's call, owner delegated): `orchestrate.py plan` saves and routes
   the list and the caller runs each task with `step` (chosen: state on disk, one copy shared with
   `/smart-task`, one step per call as chosen in part 2); one `run-plan` call running every
   Codex/OpenRouter task in a row (rejected: breaks one step per call, hits `/smart-task`'s
   10-minute `bash()` cap, no steering between tasks); skill text only (rejected: no validation, no
   state after a compaction, a second copy in `/smart-task`).

## The task list

The architect's reply gains a `tasks` array (the agent file gets the format; a Codex or OpenRouter
architect returns the same JSON in its answer):

```json
{"tasks": [
  {"id": "t1", "goal": "...", "tier": "standard", "type": "refactor",
   "files": ["src/a.py"], "depends_on": [], "acceptance": "..."}
]}
```

Architect rules (in the agent prompt):

- Split only where a part is clearly cheaper than the rest or stands on its own; otherwise return
  one task. At most 8 tasks.
- Every task must leave the test suite passing on its own. Work that cannot be split that way (for
  example a signature change and its call sites) stays in one task.
- A task's tier is `standard`, `complex` or `critical`, never above the overall tier; for
  supercritical work at most `critical` (as today).
- `files` lists the files the task is expected to touch; it guides the implementer and the brief,
  it is not enforced.

## `orchestrate.py plan`

```
orchestrate.py plan --task-id <parent> --task-route <tier> --plan @<file> [--objective @<file>]
orchestrate.py plan --task-id <parent> --next [--done <tid> --model <m> ...]
```

- **Create** (`--plan`): reads the architect's reply from the file (the last decodable
  `{"tasks": [...]}` object, as `parse_findings` does), validates it and writes
  `.claude/orchestrator/runs/<parent>/plan.json` plus one brief per task
  (`runs/<parent>/tasks/<tid>.md`: the overall objective, this task's goal, files, acceptance, the
  other tasks' goals marked "not yours", and "do only this task").
- **Validation:** ids match `t\d{1,2}` and are unique; every `depends_on` names an earlier task (so
  the file order is a valid order and there are no cycles); tier within the allowed range; the
  keyword safety floor (`classify_task.classify`) runs on each goal and raises the tier when it
  floors higher; `files` are relative paths without `..`; the sub-task id `<parent>.<tid>` matches
  `TASK_ID_RE`. Clamps (tier, floor) are applied and reported; anything else invalid, or a single
  task, means **no split**: the result says so with the reason and the caller continues exactly as
  today (the plan text goes to one implementer at the overall tier).
- **Next** (`--next`): `--done <tid>` marks that task done and records every model that wrote its
  code (`--model`, repeatable). It prints the next task whose dependencies are done: sub-task id,
  tier, type and brief path; or `complete` with every implementation model recorded, for the final
  review's `--implementation-model` flags.
- Output: one JSON object under the runner's 2,000-character cap, same compaction rules as `step`.
- Exit codes as `step`: 0 with a status inside, 2 invalid configuration, 1 internal error.

## Running a split task

For each task, the caller runs the existing step:

```
orchestrate.py step --role implementation --task-route <task tier> --task-id <parent>.<tid>
    --parent-task-id <parent> [--task-type <type>] --brief @runs/<parent>/tasks/<tid>.md
```

- The sub-task id gives each task its own place in the adaptive Claude/Codex split; the parent id
  already carries OpenRouter approvals (task and `:review`) and the supercritical effort to
  sub-tasks, so no new approval rule is needed. An `ask` result for a task is asked as today.
- Codex/OpenRouter tasks run the tests and one fix pass inside `step`; after a Claude task the
  caller runs `orchestrate.py tests`, with the same one fix pass on the same engine.
- Tests still failing after the fix pass, `failed`, `blocked` or `paused`: stop and ask the owner
  (headless `/smart-task`: stop with the existing stop result). Finished tasks' edits stay in the
  tree; the result lists which tasks are done.
- After the last task: one `review` and one `style_review` step at the **overall** tier and task id,
  with one `--implementation-model` per recorded model. Fixes for findings go to an implementation
  step at the overall tier (a handoff with the findings). Then the docs pass, as today.

## Session side

- SKILL.md step 8: when the architect returns more than one task, run `orchestrate.py plan`, then
  the loop above, one line per task to the user (task, tier, engine, outcome).
- The hook's per-prompt text gets at most one short line (the 2,400-character budget holds).
- The "never downgrade critical" rule keeps applying to re-tiering a whole task; only sub-tasks of
  a split may sit below it.

## `/smart-task`

Its `plan()` already runs the architect for complex and harder routes. It asks for the task list
(the plan schema gains `tasks`), calls `orchestrate.py plan`, and when the list splits, replaces
its single implementation with the loop above, keeping its own fix and escalation ladder per task
(escalation stays pinned at the task's tier). A plan made after an upgrade into a planned route,
mid-implementation, is not split (it is added as context, as today). The review and docs passes run
once, at the workflow's route. The result object keeps its fields (`implementation` describes the
last task) and gains `tasks: [{id, tier, engine, model, tests}]`.

## Decisions settled after the builder check (Claude's calls)

- **Where tiers are enforced:** only in `plan`. `step` knows nothing about splits; it routes the
  tier it is given. `plan` is therefore the single gate: tier range, the cap below the overall
  tier, the keyword floor per goal. The final review at the overall tier is the quality backstop.
- **Clamped vs no split:** a list whose tiers were clamped or floored still splits (the clamps are
  reported). No decodable `{"tasks": [...]}` (for example a plain-text Codex plan), any other
  validation error, or one task: no split, old flow.
- **Plan state:** each task is `pending` or `done`. A task that stopped (failed tests, `failed`,
  `blocked`, `paused`) stays `pending`; `--next` returns it again, so a later session resumes by
  rerunning it, or the owner stops. No skip: later tasks may depend on it.
- **`--next` is idempotent:** without `--done` it returns the same task; `--done` for a task
  already done adds any new `--model` values and changes nothing else.
- **Models that wrote code:** `step` adds `model` to each fallback event, so a fallback mid-task
  keeps the earlier model. The caller passes the result's `model` plus every fallback event's
  model with `--done`; for a Claude task, the agent's model.
- **Sub-task ids everywhere inside a task:** `tests`, the fix handoff and the run directory use
  `<parent>.<tid>`; only the plan files, the final review, the review fixes and the docs pass use
  the parent id.
- **Review diff:** tasks are not committed between each other, so the existing review request
  (`git diff HEAD` plus untracked files) covers every task's change.
- **Tests after every task are a gate:** a red suite after an intermediate task, once its fix pass
  is spent, stops the run and asks the owner (the architect rule that every task leaves the suite
  passing makes this the exception).
- **Reused parent id:** `plan --plan` refuses (status `failed`, reason given) when an unfinished
  `plan.json` exists for that id; a finished one is replaced.

## Constraints

- Standard library only; Python 3.8-compatible; `from __future__ import annotations`.
- All text through `engine_state.redact`; validate ids and paths before they reach a shell.
- Offline tests only (fake CLIs, workflow harness); never Fable in tests.
- Plugin version bump (user-visible change).

## Left to the builder

- The exact brief wording and the `plan.json` layout.
- How the session and the workflow word the per-task line.
- How the workflow tests are adapted, as long as each behavior they cover stays covered.
