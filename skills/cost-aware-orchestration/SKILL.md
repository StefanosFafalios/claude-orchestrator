---
name: cost-aware-orchestration
description: Use automatically for every nontrivial coding, debugging, refactoring, testing, architecture, migration, security-sensitive, or multi-step task. Chooses the cheapest sufficient Claude model and effort, routes work between Claude, Codex and OpenRouter models based on quota and budget, creates resumable handoffs, and preserves independent review.
---

Always apply this skill before beginning a nontrivial task. It is the default
execution policy for this project, not an optional command.

Do not apply it to:
- Simple conversational questions
- Reading one small file
- A single trivial formatting change
- Explicit user requests to bypass orchestration

If the injected context says `ORCHESTRATION POLICY DISABLED` (project config has
`"automatic": false`), do not run this workflow automatically; use it only when the
user invokes `/cost-aware-orchestrator:smart-task`.

`<scripts>` below is `${CLAUDE_PLUGIN_ROOT}/scripts`; the injected context prints its
absolute path as `Plugin scripts:`.

Workflow:

1. Read `.claude/orchestrator.config.json` if present. When the injected context says there is none, ask as it
   says; only on yes copy the template, leave test/lint/typecheck empty until detected or configured, and
   touch nothing outside `.claude/`. On no, continue with plugin defaults.
2. Classify as the injected context says: its rubric, its keyword floor and, when shown, its `decide_route.py`
   line (the prompt goes through a file, never quoted into a shell). Never go below a floor; raise it from the
   conversation; an approval keeps the approved tier.
   When the hook shows type rows, state `route=<tier>/<type>` for a clear type and pass
   `--task-type <type>` on routing calls; an unknown type uses the tier row and the reviewer
   capability and different-model rules still apply.
3. Check engine state:
   python3 "<scripts>/engine_state.py" status
4. Run every routed step in one call (any role: implementation, review, style_review, docs,
   scout, architecture, research):
   python3 "<scripts>/orchestrate.py" step --role <role> --task-route <route> --task-id <task-id> --brief @<file>
   (Bash `run_in_background` when it may run Codex or OpenRouter research; review and style add one
   `--implementation-model` per model that wrote code; research adds `--query @<file>`). It
   routes, runs Codex or OpenRouter, falls back once per engine on exit 42/44 with a handoff,
   keeps full logs in `log_dir` and prints one short JSON object. Act on `status`:
   - `done`: use `answer`, `files_changed`, `tests` or `findings`; `requires_human_review` flags a human.
   - `agent`: Claude was routed: launch `agent` with its `model`, `effort` and `prompt`; always pass
     the returned `effort`. If that agent reports a usage limit, call `step` again with `--limited-engine claude --completed @<f>
     --remaining @<f>`.
   - `ask`: subscriptions come first; OpenRouter bills per token and is never used without the
     user's yes. Ask with AskUserQuestion: OpenRouter `<model>` (pay per use), the returned
     `subscription_route` if any, or stop. On yes run `engine_state.py approve-openrouter
     --task-id <task-id>` (plus `--role review` for a review or style offer: a task's yes never
     covers its reviewers) and repeat the same `step` call.
   - `paused`: an OpenRouter run paused over its budget: tell the user and ask continue
     (`openrouter_run.py --resume <run_id>`, with Bash `run_in_background`) or stop
     (`--stop <run_id>`); never retry it yourself.
   - `failed`: an ordinary error: report it, no fallback. `blocked`: no engine: ask the user.
   The router is model-centric and the task id enables the adaptive split, so healthy Claude
   and Codex share standard and complex work; `engine: codex` is a normal outcome.
   `route_engine.py` alone shows a route without running it. Headless runs never use OpenRouter.
   Any script exiting 2 means invalid configuration: report the error and stop.
5. Use the selected Claude model and effort for normal work. Trivial tasks: do them
   directly, no subagents, no review fan-out. At standard or above, a step you do yourself although its
   row names an agent or engine needs the line `inline: <role>, <reason>`. Never review your own code inline: if no
   reviewer can run, say it is unreviewed and ask.
6. Use the `scout` role for repository exploration. When a nontrivial task needs outside
   knowledge (current docs, API facts, recent changes), run the `research` step; the query must
   be generic, with no code, paths or project names (OpenRouter receives only the query).
7. Use the `implementer` agent for standard implementation.
8. Use the `architect` agent for critical work, and for complex work if the design or root cause is unclear.
   `supercritical` work (frontier reasoning; picked by the session, a confident decider or step 11)
   goes to Opus, which only reasons, maps the task into sub-tasks (each at most `critical`)
   and reviews; it never implements. Its effort is the row's unless the user names one; record that override with
   `engine_state.py set-effort --task-id <id> --effort <e>`.
   Split plans: save the architect's reply to a file and run `orchestrate.py plan --task-id <id>
   --task-route <route> --plan @<reply> --objective @<brief>`. `no_split`: one implementer as usual.
   `split`: per task (`next`), one line to the user (task, tier, engine, outcome), then
   `step --role implementation --task-route <tier> --task-id <sub_task_id> --parent-task-id <id>
   [--parent-task-id <id's own parent>] [--task-type <type>] --brief @<brief>`, after a Claude task `tests --task-id <sub_task_id>` with
   step 11's one fix pass, then `plan --task-id <id> --next --done <tid> --model <m>...` (the result's
   `model` plus each fallback event's `model`; the agent's model for Claude). Red tests, `failed`,
   `blocked` or `paused`: record its writers (`plan --next --model <m>...`), stop and ask (the task stays pending). `complete`: review and style once
   at the overall route (`top_tier` when higher) with one `--implementation-model` per
   `implementation_models`, fixes at that tier, docs last. Only split tasks may sit below the overall tier.
9. When executing a written plan, including Superpowers `executing-plans` or
   `subagent-driven-development`, treat each plan task as its own task: classify and
   run its steps with `orchestrate.py step --task-id <plan-task-id>`: the `implementer` agent or
   Codex/OpenRouter as routed, then the `reviewer` as routed.
   Do not dispatch generic subagents with the session model for plan tasks;
   brainstorming and plan writing stay in the session.
   Token economy: every subagent reply is resent as input on each later turn, and OpenRouter
   bills each agent step for its whole context. Brief subagents with file paths, not pasted
   content or session history; keep their replies to the agents' `## Reporting` format. The
   runner already sends OpenRouter reviews as one call and compacts agentic runs at 64k tokens.
10. Re-tier at most once per task, as in `references/routing-policy.md#re-tiering`: rerun
   `route_engine.py` with the scout's route or one step up/down from the implementer
   (never below the safety floor or down from critical or supercritical), plan if it became complex/critical, and hand off.
11. Tests: a Codex/OpenRouter implementation step runs the configured test command and one fix
   pass on the same engine itself (`tests` in its result). After a Claude implementer, run
   `orchestrate.py tests --task-id <task-id>`; on failure give the same engine one fix pass with
   only the failing output (via a handoff). If it still fails, hand it once to another engine
   (`--exclude-engine`, or one Claude tier up), then stop and ask.
   A critical task still red after this ladder is handed off and rerun once as `supercritical`, without
   asking; if that also fails, stop and ask. Every other tier, and any sub-task of a split plan, still
   stops and asks. `/smart-task` stops and reports; the session applies this rule and runs the rerun
   inline, not through `/smart-task` (its handoff path skips the plan):
    - Order: `architecture` step at `supercritical` with the failure output in the brief, then
      implementation, tests, review.
    - The review passes every model that wrote code in the failed run as `--implementation-model` (from a
      workflow result: `writers`). If Opus was one of them (usual after a tier-up), no Claude model can
      review; Astra, or Fable after a yes, may, but a human also checks.
    - At `supercritical` the ladder has no tier-up to Opus: one fix pass, another engine if one serves
      the row, then stop and ask.
12. Review with `orchestrate.py step --role review` and, in parallel, `--role style_review` (given the
   lint output if configured). The reviewer is chosen by capability, not engine: the cheapest
   model in the route's row at least as capable as every implementer, never one of them.
   Claude reviews come back as the `reviewer` / `style-reviewer` agent call; Codex and OpenRouter
   reviews come back as `findings`. Trivial tasks get no review.
13. The runner handles exit 42 (usage limit) and 44 (logged out, model unsupported, CLI cannot launch) itself: it
    marks the engine (only the model for model unsupported), writes the handoff and re-routes once per engine (`fallback_events`).
    Exit 43 is `status: paused` (step 4). After a resumed run exits 0, finish the task: run the
    tests, the review (one `--implementation-model` per model that wrote code) and the docs
    pass. Never relaunch the whole task.
14. Never delegate authentication, permission, network, or ordinary tool errors as quota
    failures. Exit code 1 is an ordinary failure: report it.
15. If all engines are constrained, stop fan-out and require human approval.
16. After completion, run `engine_state.py record-result` for each engine used and save
    the final summary to `.claude/orchestrator/results/<task-id>.md`. When a nontrivial
    task passed its tests and review without needing a human, and the project config does not set
    `docs_sync.doc_updater` to `false`, run `--role docs` last. First
    `mkdir -p .claude/orchestrator/runs/<task-id> && python3 "<scripts>/docs_check.py" report > .claude/orchestrator/runs/<task-id>/docs-report.json`
    (exit 0 or 1 wrote a report; on 2, `rm -f` that file and go on without it), then the docs step with "Start from the docs-sync
    report at <that path>." in the brief: `doc-updater` on Claude; for Codex and OpenRouter the runner adds the
    `doc-updater` rules itself, so never paste them into the brief. It updates only AI instruction
    docs, when needed; relay its `user_docs` (README-type docs it never edits) to the user.

All delegated work follows `references/coding-standards.md`. The full routing table is
in `references/routing-policy.md`.
