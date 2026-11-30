# Step runner (`orchestrate.py step`) design

Part 2 of the cost-efficiency work. Part 1 (subscription-first routing) shipped in PR #13; part 3
(automatic task splitting) comes later and builds on this runner.

## Intent

Each delegated step costs the main session 4–8 tool calls today: route, write a handoff, run
Codex or OpenRouter, on a limit mark it / hand off / route again / run again, record the result.
Every call is a turn on the most expensive context, and every output (a Codex or OpenRouter run
can print thousands of lines) stays in the conversation and is re-sent on every later turn.
`/smart-task` pays the same chain in Haiku agents: each shell command there is one Haiku agent.

The runner does a whole step in one call, keeps the full output on disk and returns a compact
result, the way Code Mode turns many tool calls into one script run.

## Goals

- One call per step for any role (implementation, review, style review, docs, scout,
  architecture, research) on Codex or OpenRouter.
- About 10 lines back (hard cap 2,000 characters on stdout); full logs under the run directory.
- Same rules as today: subscriptions first, OpenRouter never without a yes (a review needs its
  own `--role review` yes), exit 42/44 fall back once per engine, exit 43 is passed back and
  never retried, headless runs never get offers.
- One implementation of the chain: `/smart-task` calls the runner instead of its own copy.
- The Claude review agent is renamed `reviewer`; the `codex-reviewer` relay agent is deleted.

## Non-goals

- Running Claude steps from the runner. A script cannot launch a subagent, and `claude -p`
  starts a full session (about 20k tokens) that could trigger the plugin's own hooks. For a
  Claude route the runner returns the exact agent call instead.
- Several steps per call (the owner chose one step per call).
- Automatic task splitting (part 3).
- Changing routing rules, capability scores or quotas.

## Anti-goals

- Spending on OpenRouter that the owner did not approve, including through a fallback.
- Losing information the session needs: a decision, an error, a findings list, a paused run.
- A second copy of the chain logic that can drift from the first.

## Approaches considered

1. **Runner plus `/smart-task` switched to it, in one project (chosen by the owner).** One copy
   of the chain; `/smart-task` drops from about 4 Haiku agents per step to 1; its tests run real
   shell commands against the fake CLIs, so they keep checking behavior through the switch.
   Cost: a bigger project and rework of some workflow tests.
2. Runner now, `/smart-task` later: smaller first delivery, but two copies of the handoff,
   fallback and recording logic until the switch.
3. (Rejected earlier) make `/smart-task` the default for every task: heavier per step and no
   steering mid-task.

## Interface

```
orchestrate.py step --role <role> --task-route <tier> --task-id <id>
    [--task-type <type>] [--parent-task-id <id>] [--permission-mode <m>] [--headless]
    [--brief @file | --handoff <file>]           # what to do (implementation/docs/scout/...)
    [--implementation-model <m> ...]             # review/style: every model that wrote code
    [--relevant-file <path> ...]
    [--exclude-engine <e> ...]
    [--limited-engine <e> --completed @file --remaining @file]   # a Claude agent hit its limit
    [--query @file]                              # research only: the generic query, never task text
    [--no-tests]

orchestrate.py tests --task-id <id>              # run the configured test command, compact result
```

- Python, standard library, imports `route_engine`, `engine_state`, `write_handoff` and
  `model_map` in process (the house pattern: other scripts import from `engine_state`) and runs
  the existing wrappers (`codex_with_fallback.sh`, `openrouter_run.py`, `review_run.py`,
  `research_run.py`) as subprocesses.
- Exit 0 whenever it produced a result (the status is inside), 2 for invalid configuration,
  1 for an internal error. The session never treats the runner's own exit code as a quota signal.
- `--limited-engine claude` covers the case the runner cannot see: a Claude agent the session
  launched reported a usage limit. The runner marks it, writes the handoff from the completed and
  remaining work and routes the rest with Claude excluded.

### Result (stdout, one JSON object)

`status` is one of:

| status | meaning | extra fields |
|---|---|---|
| `done` | the step ran and succeeded | `answer` (trimmed), `files_changed`, `tests`, `findings` (review/style) |
| `failed` | ordinary error (exit 1 class): report it, no fallback | `error` (trimmed) |
| `agent` | Claude route: launch this agent | `agent` (`cost-aware-orchestrator:<name>`), `model`, `effort`, `prompt` (short; points at a brief or handoff file) |
| `ask` | only an OpenRouter offer is left | `openrouter_offer`, the subscription route if any |
| `paused` | OpenRouter run paused over budget (exit 43) | `run_id`, resume/stop commands |
| `blocked` | no engine at all | `reason` |

Always present: `role`, `engine`, `model`, `effort`, `requires_human_review`,
`fallback_events`, `log_dir`. Text fields are trimmed so the whole object stays under the cap.

## Behavior per step

1. Route the role (`route_engine.route`, with the task id, parent, type, exclusions, headless).
2. `engine: none` with an offer → `ask`; without → `blocked`. `engine: claude` → `agent`, with the
   brief or a written handoff in the run directory.
3. Codex or OpenRouter: write the handoff (or the review request), run the wrapper with the
   role's sandbox (`workspace-write` for implementation and docs, `read-only` otherwise), keep
   stdout, stderr and the last message in the step's log directory.
4. Exit 42 or 44: `mark-limit` / `mark-unavailable`, write a handoff with completed and remaining
   work, route again excluding every engine tried, at most one attempt per engine. The next route
   may return `agent` (Claude takes over with the handoff) or `ask`.
5. Exit 43: `paused`, never retried.
6. Implementation that succeeded on Codex or OpenRouter: run the configured test command; on a
   failure give the same engine one fix pass with only the failing output; report the final test
   state. Escalation to another engine stays with the caller (`--exclude-engine`), as today.
7. Record the result (`engine_state.py record-result`) for each engine that ran and was not limited.

### Reviews

The review request the `codex-reviewer` agent builds today moves into the runner: objective,
`git diff -U10 HEAD` minus `paths.exclude`, untracked files, test output, files changed, and the
review instructions (severity-ranked findings tagged correctness / efficiency / security, plus
standards / best-practice / reduction for the style review or when the style review is skipped).
Codex runs it with `codex_with_fallback.sh` in a read-only sandbox; OpenRouter in one
`review_run.py` call. The runner parses the findings JSON and returns it. Over the size limit,
the review fails with "split the diff", as today.

### Decisions settled after the builder check (Claude's calls)

- **No test command configured:** `tests: {"skipped": true}`, as `/smart-task` reports today.
  Tests still failing after the one fix pass: `status: done`, `tests.passed: false`,
  `requires_human_review: true`. `failed` is kept for an engine that broke, so the caller can tell
  the two apart.
- **`files_changed`:** the runner snapshots `git diff --name-only HEAD` plus untracked files, with a
  content hash of each, before the step; it reports the files that are new to that list or whose
  hash changed. A dirty tree before the step therefore does not count as this step's work.
- **Malformed review JSON:** `status: failed`, `requires_human_review: true`, the raw answer kept
  in the log directory. A review never silently passes.
- **After an `agent` result:** the session launches the agent. If the agent reports a usage limit,
  the session calls `step` again with `--limited-engine claude`. If it succeeds, the session runs
  `orchestrate.py tests` (compact, same format as the step's `tests` field) and then the review
  step; `engine_state.py record-result` stays at the end of the task, as today. No extra mode.
- **After `ask`:** on the owner's yes, `engine_state.py approve-openrouter --task-id <id>` (plus
  `--role review` for a review or style offer), then the same `step` call again with the same task
  id; each call gets its own step directory.
- **Headless (`/smart-task`):** offers are stripped, so `ask` never appears; `blocked` and `paused`
  stop the workflow with its existing stop result.
- **Rename:** `verifier` becomes `reviewer` with no alias. Both are the plugin's own agents; a
  permission rule naming `cost-aware-orchestrator:verifier` must be updated (noted in the README).
- **Timeouts:** the runner adds none. The callers' limits stay (Bash background in the session,
  the 10-minute `bash()` call in `/smart-task`), and the wrappers keep their own handling.
- **Scout, architecture, research on Codex/OpenRouter:** a trimmed `answer`; the full text stays in
  the log. Research takes `--query @file` and runs `research_run.py` (OpenRouter) or Codex with
  `CODEX_SEARCH=1`, as `/smart-task`'s research pass does today.

## Session side

- The skill, the routing policy and the per-prompt guidance tell the session: for any step, run
  `orchestrate.py step …` (Codex runs: Bash `run_in_background`), then act on `status`. They no
  longer spell out `write_handoff.py` + wrapper lines.
- The per-prompt rows show `review=reviewer/opus/high`, `review=reviewer[Codex]/…` or
  `review=reviewer[OpenRouter]/…`.
- The dispatch guard and every reference to `verifier` and `codex-reviewer` move to `reviewer`.

## `/smart-task`

Its routing, handoff, wrapper, mark-limit and record code paths are replaced by one `bash()` call
to `orchestrate.py step --headless` per step; Claude results (`agent`) are launched with
`agent()` as today. Its reroute, fix-escalation and docs-scope rules stay in the workflow. Its
result object keeps the same shape, so callers see no change.

## Constraints

- Standard library only; Python 3.8-compatible; `from __future__ import annotations`.
- Never print or store the OpenRouter key; all text through `engine_state.redact`.
- Validate task ids and paths before they reach a shell; quote every expansion.
- Offline tests only: the fake CLIs and the workflow harness. Never use Fable in tests.
- Plugin version bump (user-visible change).

## Left to the builder

- Run directory layout under `.claude/orchestrator/runs/<task-id>/` (one sub-directory per step).
- Exact trimming lengths within the 2,000-character cap.
- How the workflow tests are adapted, as long as each behavior they cover today stays covered.
