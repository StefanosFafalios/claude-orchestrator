# Subscription-first Routing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The router picks Claude/Codex models first and never routes to OpenRouter without the
owner's yes. It offers OpenRouter only when no subscription model fits the step or the
subscriptions are at or below 5% remaining.

**Architecture:**
- `route_engine._select` drops OpenRouter as a candidate unless OpenRouter is allowed for
  the task: either a stored approval for the task id, or `allow_openrouter=True`.
- When it is not allowed but would be needed, the route carries an `openrouter_offer`.
- The session asks the owner; a yes is stored per task id with
  `engine_state.py approve-openrouter`.
- The decider keeps its standing approval.

**Tech Stack:** Python 3.8+ stdlib, pytest, the Node workflow harness.

**Spec:** `docs/superpowers/specs/2026-11-28-subscription-first-routing-design.md`

## Global Constraints

- Python 3.8-compatible, stdlib only, `from __future__ import annotations`, smallest diff;
  comments explain why (docs/AI_CONTEXT.md).
- Default ask line: `thresholds.openrouter_ask_pct` = `5` (percent remaining, inclusive: 5% asks).
- OpenRouter is never picked without an approval. The only standing approval is the decider.
- Headless routes (`headless=True`) never carry an offer.
- An approval never bypasses the OpenRouter budget pause (exit 43) or the spend caps. Those
  stay in `openrouter_run.py`, `review_run.py` and `decide_route.py`, unchanged.
- Rows, scores and efforts in `templates/orchestrator.config.json` are unchanged.
- Bump `.claude-plugin/plugin.json` 0.16.1 → 0.17.0.
- Tests never touch the network or the real `claude`/`codex`.
- Verification:
  - `~/anaconda3/bin/python3 -m pytest -q` (about 200 s; system python lacks pytest)
  - `ruff check .`
  - `shellcheck scripts/*.sh`

## Review Focus

1. **An approval stored for a parent task applies to its sub-tasks.** Expect: routing with
   `--parent-task-id <approved>` allows OpenRouter, mirroring supercritical efforts. Test in
   Task 2.
2. **OpenRouter itself is limited or over its cap while a subscription is at 4%.** Expect: no
   offer, the subscription route only, never an offer that cannot run. Test in Task 2.
3. **Style review when only OpenRouter could run it.** Expect: `none` (the main review covers
   style) and no question asked. Test in Task 2.
4. **The hook output length.** The ask line is added only when an offer is shown, so a normal
   prompt's context does not grow. Test in Task 4.
5. **The excluded engine after a 42.** With Claude excluded and Codex limited, expect an offer,
   not a silent OpenRouter pick. Test in Task 2.

---

### Task 1: Approval state and the ask threshold

**Files:**
- Modify: `scripts/engine_state.py` (`default_state`, `load_state`, `build_parser`, `main`)
- Modify: `templates/orchestrator.config.json` (`thresholds`)
- Test: `tests/test_engine_state.py`

**Interfaces:**
- Produces:
  - `state["openrouter_approvals"]: dict[str, str]`: task id → ISO-8601 UTC time of the yes.
    It is loaded like `supercritical_efforts`. `reset` clears it.
  - The CLI `engine_state.py approve-openrouter --task-id <id>` validates the id with
    `TASK_ID_RE` (exit 2 otherwise) and writes under `state_lock`.
  - `config["thresholds"]["openrouter_ask_pct"] == 5`.

- [ ] **Step 1: Write failing tests**
  - `test_approve_openrouter_records_task`: run `main(["approve-openrouter", "--task-id", "t1"])`,
    then expect `"t1" in load_state()["openrouter_approvals"]`.
  - `test_approve_openrouter_rejects_bad_id`: `--task-id "a b"` returns 2.
  - `test_reset_clears_openrouter_approvals`.
  - `test_template_has_openrouter_ask_pct`: `load_config()["thresholds"]["openrouter_ask_pct"] == 5`.
- [ ] **Step 2: Run them.** Run `pytest tests/test_engine_state.py -q -k "approve or ask_pct or clears_openrouter"`. Expect: FAIL.
- [ ] **Step 3: Implement.**
  - Copy the `set-effort` pattern: the parser, the `TASK_ID_RE` check (extend the condition
    to both commands) and the branch inside `state_lock`.
  - Add `"openrouter_ask_pct": 5` next to `near_limit_pct` in the template.
- [ ] **Step 4: Run them.** Run the same command. Expect: PASS.
- [ ] **Step 5: Commit.** `git commit -m "Record per-task OpenRouter approvals and the 5% ask line"`

### Task 2: Subscription-first selection with an OpenRouter offer

**Files:**
- Modify: `scripts/route_engine.py` (`_select`, `_route`, `route`, `main`, module docstring)
- Test: `tests/test_route_engine.py` (new tests, plus updates to existing OpenRouter tests)

**Interfaces:**
- Consumes: from Task 1, `state["openrouter_approvals"]` and
  `config["thresholds"]["openrouter_ask_pct"]`.
- Produces:
  - `route(..., allow_openrouter: bool = False)`, the last keyword parameter. OpenRouter is
    allowed when `allow_openrouter` is true, or `task_key` or `parent_task_id` is in
    `state.get("openrouter_approvals", {})`.
  - A result may carry `"openrouter_offer": {"model": <OpenRouter engine name>,
    "canonical_model": <id>, "effort": <effort>, "reason": <str>}`. It sits next to the usual
    fields, and `engine` may be `"none"`.
  - When allowed and the offer conditions hold, the result is the OpenRouter route itself
    (`engine: "openrouter"`) and has no offer.
  - A new CLI flag is not needed: approvals reach the CLI through `--task-id`/`--parent-task-id`.

The offer rule inside `_select`, given the row `model_ids`:

```
subs   = engines in ("claude", "codex") that are enabled, not excluded, not "limited",
         and serve some row model
roomy  = [e for e in subs if engines.remaining(e) > ask_pct]
or_m   = first row model with an OpenRouter engine name, if OpenRouter is enabled,
         not excluded and not "limited"
offer  = or_m and not roomy
picked = the existing selection run with OpenRouter treated as not enabled
if offer and allowed: return the OpenRouter route for or_m (reason "approved OpenRouter: ...")
else: return picked, with offer attached when offer is true (picked may be None -> engine none)
```

The adaptive split: delete the `if "openrouter" in healthy:` block. OpenRouter is never in
`healthy` now.

- [ ] **Step 1: Write failing tests.** Use the file's `state()` helper and `enable_openrouter`,
  plus a fixture variant that puts a cheap OpenRouter-only model **first** in a row, as the
  shipped DeepSeek rows do.
  - `test_subscription_model_beats_cheaper_openrouter_model`: an OpenRouter-only model is
    first in the scout row and Claude is healthy. Expect `engine == "claude"`,
    `model == "haiku"`, no `openrouter_offer`.
  - `test_review_prefers_subscription_over_openrouter`: the complex review row has an
    OpenRouter-only model first and the implementer is sonnet. Expect the engine to be in
    `("claude", "codex")`.
  - `test_openrouter_only_row_returns_offer`: a row whose only model is OpenRouter-only.
    Expect `engine == "none"` and `result["openrouter_offer"]["model"]` set.
  - `test_low_subscription_quota_offers_openrouter`, parametrized over
    `claude_pct, offer in [(4, True), (5, True), (6, False)]` with Codex limited. Expect
    `engine == "claude"` and `("openrouter_offer" in result) == offer`.
  - `test_approval_routes_to_openrouter`: with the 4% state and
    `state["openrouter_approvals"] = {"t1": "x"}`, `route(..., task_key="t1")` gives
    `engine == "openrouter"`.
  - `test_parent_approval_covers_subtask`: the approval is stored for `"p1"` and the route
    uses `parent_task_id="p1"`. Expect `engine == "openrouter"`.
  - `test_headless_gets_no_offer`: the OpenRouter-only row with `headless=True`. Expect
    `engine == "none"` and no offer.
  - `test_no_offer_when_openrouter_limited`: Claude at 4% and OpenRouter `limited`. Expect
    Claude and no offer.
  - `test_excluded_claude_with_codex_limited_offers`: `exclude=("claude",)`. Expect
    `engine == "none"` and an offer.
  - `test_style_review_never_offers`: OpenRouter-only style row. Expect `engine == "none"`
    and no offer.
  - `test_adaptive_split_never_picks_openrouter`: loop over 50 task keys on the balanced
    standard row with all three engines healthy. Expect no `"openrouter"`.
- [ ] **Step 2: Run them.** Run `pytest tests/test_route_engine.py -q`. Expect: the new tests
  FAIL.
- [ ] **Step 3: Implement `_select(engines, model_ids, task_key=None, split=False, exclude=(), route_name="", allow_openrouter=False)`.**
  - Return the selection dict, with the optional `"offer"` key holding the canonical id.
  - `_result` turns the offer into `openrouter_offer` (using
    `model_map.engine_name(config, id, "openrouter")` and the effort). It keeps the offer on
    the `engine: none` result too: `_none` plus the offer.
  - Thread `allow_openrouter` through `_route` to every `_select` call.
  - Review loop: stop at the first tier whose result has an engine **or** an offer.
  - `style_review`: the existing `_none` return drops any offer.
  - `route`: strip `openrouter_offer` when `headless`.
- [ ] **Step 4: Update existing tests.** Update the tests that expected an OpenRouter pick
  without approval:
  - `test_codex_model_missing_from_account_is_served_by_openrouter`
  - `test_shipped_critical_implementation_moves_to_opus_on_openrouter`
  - `test_three_way_split_uses_every_healthy_engine`
  - `test_split_excludes_openrouter_models_served_later_by_healthy_engine`
  - `test_split_openrouter_uses_first_model_not_served_by_healthy_engine`
  - `test_shared_model_uses_openrouter_when_codex_constrained`
  - `test_shared_model_uses_openrouter_when_codex_excluded`
  - any others the run shows

  Each one either:
  - stores an approval for its task key and keeps its assertion, when the test is about
    OpenRouter execution, or
  - asserts the offer instead, when it is about selection.

  Delete the two split-only-OpenRouter tests; the behavior they pinned is removed. In the
  ledger, list each test you changed and which way you changed it.
- [ ] **Step 5: Run the file.** Run `pytest tests/test_route_engine.py tests/test_model_map.py -q`.
  Expect: PASS.
- [ ] **Step 6: Commit.** `git commit -m "Route to subscription models first; offer OpenRouter instead of picking it"`

### Task 3: Keep the decider on its standing approval

**Files:**
- Modify: `scripts/decide_route.py` (`decider_route`)
- Test: `tests/test_decide_route.py`, `tests/test_decide_confidence.py`

**Interfaces:**
- Consumes: `route(..., allow_openrouter=True)` from Task 2.

- [ ] **Step 1: Run the decider tests.** Run `pytest tests/test_decide_route.py tests/test_decide_confidence.py -q`.
  Expect: FAIL. `route` now withholds OpenRouter, so the decider falls back with "no decider
  model is available on OpenRouter".
- [ ] **Step 2: Pass `allow_openrouter=True`.** In `decider_route`, pass it to the `route(...)`
  call, with a one-line comment: the owner's standing yes for the decider, 2026-11-28.
- [ ] **Step 3: Add a test.** Add `test_decider_runs_without_task_approval`: empty
  `openrouter_approvals`, and `usable(config, state)` is True with OpenRouter healthy.
- [ ] **Step 4: Run the tests.** Run the same command. Expect: PASS.
- [ ] **Step 5: Commit.** `git commit -m "Keep the OpenRouter decider on the owner's standing approval"`

### Task 4: Show offers in the prompt hook and the skill

**Files:**
- Modify: `hooks/scripts/inject_orchestration_context.py` (`steps_for` `choice`, the "No engine
  available" branch, `directive`)
- Modify: `skills/cost-aware-orchestration/SKILL.md` (the routing steps)
- Test: `tests/test_hooks.py`

**Interfaces:**
- Consumes: `openrouter_offer` from Task 2.
- Produces, as the exact hook text:
  - When a result has engine `none` and an offer, `choice` renders it as
    `ask:OpenRouter/<offer model>/<effort>`.
  - When a result has an engine and an offer, it renders the normal choice followed by
    ` or ask:OpenRouter/<offer model>/<effort>`.
  - When the implementation route is `none` with an offer, the row is not "No engine
    available". It renders `implement=ask:OpenRouter/...`.
  - `steps_for` passes `task_key` to the style, docs and scout routes, so a stored approval
    applies to them.
  - When any row contains `ask:OpenRouter`, `directive` appends this one line:

    `ask:OpenRouter = pay per use, never without a yes: AskUserQuestion (OpenRouter <model> / subscription route if shown / stop); on yes run engine_state.py approve-openrouter --task-id <id>, then route_engine.py with that --task-id.`

- [ ] **Step 1: Write failing tests.**
  - `test_openrouter_only_review_shows_ask`: supercritical review with Codex limited. Expect
    the row to contain `review=ask:OpenRouter/` and the output to contain `approve-openrouter`.
  - `test_no_ask_line_without_offer`: all subscriptions healthy and OpenRouter enabled.
    Expect `"ask:OpenRouter"` not in the output and `"approve-openrouter"` not in the output.
  - `test_approved_task_shows_openrouter_route`: an approval is stored for the hook's task
    key (`sha256(prompt + "\0" + session_id)[:16]`). Expect the row to show `[OpenRouter]` or
    `codex-reviewer[OpenRouter]`.
- [ ] **Step 2: Run them.** Run `pytest tests/test_hooks.py -q`. Expect: the new tests FAIL.
- [ ] **Step 3: Implement the rendering above.** Update these existing tests to expect the
  offer, or store an approval:
  - `test_openrouter_shown_when_enabled`
  - `test_openrouter_review_row_and_run_line`
  - `test_openrouter_implementation_row_delegates`

  Decide which case each one is, the same way as in Task 2.
- [ ] **Step 4: Update `SKILL.md`.** After `route_engine`, add one step:
  - If the result has `openrouter_offer`, ask the owner with AskUserQuestion: OpenRouter
    `<model>` (pay per use), the subscription route when `engine` is not `none`, or stop.
  - On yes, run `approve-openrouter --task-id <id>` and re-route with the same `--task-id`.
  - Headless sessions never use OpenRouter.
- [ ] **Step 5: Run the tests.** Run `pytest tests/test_hooks.py -q`. Expect: PASS.
- [ ] **Step 6: Commit.** `git commit -m "Ask before OpenRouter: show offers in the prompt hook and skill"`

### Task 5: Workflow tests, docs and version

**Files:**
- Modify: `tests/test_workflow.py` (the OpenRouter execution tests)
- Modify: `workflows/smart-task.js` only if a test shows the workflow mishandles a `none`
  route that carries an offer. It is headless, so it should never see one.
- Modify: `docs/AI_CONTEXT.md` (the adaptive-split sentence), `.claude-plugin/plugin.json`
  (0.17.0)

**Interfaces:**
- Consumes: approvals by task id (Task 1). The workflow's `TASK_ID` is `ARGS.task_id` when it
  matches `SAFE_ID`.

- [ ] **Step 1: Run the workflow tests.** Run `pytest tests/test_workflow.py -q`. Expect
  failures in the tests that run work on OpenRouter, for example:
  - `test_scout_and_style_review_run_on_openrouter`
  - `test_doc_updater_runs_on_openrouter_with_agent_rules`
  - `test_fallback_claude_to_openrouter_when_codex_limited`
  - the research-on-OpenRouter tests
  - `test_main_review_on_openrouter_is_one_call`
- [ ] **Step 2: Fix them.** Those tests exercise OpenRouter execution, so give each a fixed
  `task_id` in the workflow args and store an approval for it in the project's
  `engine-state.json` before running. Put that in the `openrouter` fixture or a small helper
  next to it. Keep their assertions. Add
  `test_headless_workflow_never_uses_openrouter_without_approval`: Claude limited and Codex
  limited, OpenRouter enabled, no approval. Expect the workflow to stop for a human, with no
  `openrouter_run.py`/`review_run.py` command issued.
- [ ] **Step 3: Update `docs/AI_CONTEXT.md`.** Replace the sentence "In the adaptive split
  OpenRouter only takes a row model that no healthy Claude or Codex engine serves (a later one
  in the row if needed)." with: Claude and Codex models are chosen first; OpenRouter is never
  picked without the owner's yes (a per-task `approve-openrouter`, or the decider's standing
  approval); the router offers it (`openrouter_offer`) when no subscription engine serves a
  row model or all of them are at or below `thresholds.openrouter_ask_pct` (5%) remaining.
  Bump `plugin.json` to 0.17.0.
- [ ] **Step 4: Run the full verification.** Run
  `~/anaconda3/bin/python3 -m pytest -q && ruff check . && shellcheck scripts/*.sh`.
  Expect: all pass.
- [ ] **Step 5: Commit.** `git commit -m "Approve OpenRouter per task in workflow tests; document subscription-first routing"`
