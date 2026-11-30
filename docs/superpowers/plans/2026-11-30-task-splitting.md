# Task Splitting Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The architect returns a task list; `orchestrate.py plan` validates and stores it; each task runs as its own routed step at its own tier, one after another; one review at the overall tier checks the whole change.

**Architecture:** A `plan` sub-command in `scripts/orchestrate.py` (create with `--plan`, walk with `--next`) keeps `plan.json` and one brief per task under `.claude/orchestrator/runs/<parent>/`. Callers (the session per SKILL.md, and `workflows/smart-task.js`) run each task with the existing `step` command using the sub-task id `<parent>.<tid>` and `--parent-task-id <parent>`, then review once at the parent's tier.

**Tech Stack:** Python 3.8+ standard library, plain JavaScript workflow, pytest with the fake CLIs and `tests/workflow_harness.mjs`.

**Spec:** `docs/superpowers/specs/2026-11-30-task-splitting-design.md`

## Global Constraints

- Standard library only; Python 3.8-compatible; `from __future__ import annotations`.
- All text through `engine_state.redact`; validate ids and paths before they reach a shell; quote every expansion.
- Offline tests only (fake CLIs, workflow harness); never Fable in tests.
- `plan` output: one JSON object under the runner's 2,000-character cap (`compact`); exit 0 with a status inside, 2 invalid configuration, 1 internal error.
- Tasks: at most 8; ids `t\d{1,2}`; tiers `standard`, `complex`, `critical`; never above the overall tier (supercritical: at most `critical`); split only for overall routes `complex`, `critical`, `supercritical`.
- One after another, in file order (every `depends_on` names an earlier task). No review per task. Tasks are not committed between each other.
- Hook text stays within its 2,400-character budget (existing test).
- Plugin version bump: `.claude-plugin/plugin.json` to `0.19.0`.
- Test command: `~/anaconda3/bin/python3 -m pytest -q` (system python lacks pytest); also `ruff check .` and `shellcheck scripts/*.sh`.

**Decision taken while planning:** the keyword floor runs on each task's goal plus its file list, after the cap, and wins over the cap (a sub-goal that names an auth or payment area is never cheaper than the floor, even under a `complex` parent). Spec order "clamp, then floor raises"; cost if wrong: such a task costs more than the overall tier.

## Review Focus

1. An architect reply that wraps the JSON in prose or a code fence, or quotes an example list before its real one: the last decodable `{"tasks": [...]}` wins (Task 1 test `test_tasks_json_inside_prose_last_one_wins`).
2. A `depends_on` naming itself, a later task or an unknown id; a file path that is absolute or contains `..`: no split, with the reason (Task 1 tests).
3. A sub-goal that names a critical area rated `standard`: raised by the floor and reported (Task 1 `test_keyword_floor_raises_a_task`).
4. Resuming after a compaction: `--next` twice returns the same task; `--done` twice only adds models (Task 2 `test_next_is_idempotent`).
5. `/smart-task`: a task whose tests stay red stops the run before the next task, keeps it pending and runs no review (Task 3 `test_split_task_with_red_tests_stops_before_the_next`).

---

### Task 1: `orchestrate.py plan --plan` (create, validate, briefs)

**Files:**
- Modify: `scripts/orchestrate.py` (new functions, `plan` sub-parser, `main` dispatch)
- Create: `tests/test_plan.py`

**Interfaces:**
- Consumes: `compact`, `redact`, `TASK_ID_RE`, `project_dir`, `write_handoff.read_arg`, `classify_task.classify`, `classify_task.FLOOR_ROUTES`, `model_map.ROUTES`.
- Produces:
  - `parse_tasks(text: str) -> list | None`: the last decodable `{"tasks": [...]}` whose items are all dicts (same scan as `parse_findings`).
  - `validate_tasks(tasks: list, route: str, parent: str) -> tuple`: returns `(tasks, notes, reason)`; `reason` is a string when there is no split, else `None`; `tasks` are normalized dicts `{id, sub_task_id, goal, tier, type, files, depends_on, acceptance, status: "pending", models: []}`; `notes` lists cap and floor changes as `"t2: critical capped at complex"` / `"t1: standard raised to critical by the keyword floor"`.
  - `plan_root(parent: str) -> Path` = `project_dir()/.claude/orchestrator/runs/<parent>`; plan file `plan_root/plan.json`, briefs `plan_root/tasks/<tid>.md`.
  - `plan.json`: `{"parent", "route", "objective", "notes", "tasks": [...]}`.
  - CLI result on create: `{"status": "split", "plan": <plan.json path>, "tasks": [{"id", "tier", "depends_on"[, "type"]}], "notes": [...], "next": <next object>}`; `{"status": "no_split", "reason": ...}`; `{"status": "failed", "reason": "an unfinished plan exists for <parent>"}`.
  - Next object (shared with Task 2): `{"id": "t1", "sub_task_id": "<parent>.t1", "tier": ..., "type": ... or omitted, "brief": <path>}`.

- [ ] **Step 1: Write the failing tests** in `tests/test_plan.py` (reuse the `repo` fixture; `call` as in `tests/test_orchestrate.py`):

```python
TWO = {"tasks": [
    {"id": "t1", "goal": "rename the helper", "tier": "standard", "files": ["a.py"], "depends_on": [], "acceptance": "tests pass"},
    {"id": "t2", "goal": "rework the scheduler", "tier": "complex", "files": ["b.py"], "depends_on": ["t1"], "acceptance": "tests pass"}]}

def plan(repo, body, *extra, route="complex", task_id="P1"):
    f = repo / "arch.md"
    f.write_text(body if isinstance(body, str) else json.dumps(body))
    code, raw = call("plan", "--task-id", task_id, "--task-route", route, "--plan", f"@{f}", *extra)
    assert code == 0, raw
    return json.loads(raw)

def test_split_writes_plan_and_briefs(repo):
    obj = repo / "obj.md"; obj.write_text("build the scheduler")
    out = plan(repo, TWO, "--objective", f"@{obj}")
    assert out["status"] == "split" and [t["id"] for t in out["tasks"]] == ["t1", "t2"]
    assert out["next"]["sub_task_id"] == "P1.t1" and out["next"]["tier"] == "standard"
    brief = Path(out["next"]["brief"]).read_text()
    assert "build the scheduler" in brief and "rename the helper" in brief and "rework the scheduler" in brief
    saved = json.loads(Path(out["plan"]).read_text())
    assert [t["status"] for t in saved["tasks"]] == ["pending", "pending"]

def test_tasks_json_inside_prose_last_one_wins(repo):
    text = 'Example: {"tasks": [{"id": "t9", "goal": "x", "tier": "standard"}]}\nReal:\n```json\n' + json.dumps(TWO) + "\n```"
    assert [t["id"] for t in plan(repo, text)["tasks"]] == ["t1", "t2"]

@pytest.mark.parametrize("body, reason", [
    ("plain text plan", "no task list"),
    ({"tasks": [TWO["tasks"][0]]}, "one task"),
    ({"tasks": [dict(TWO["tasks"][0], depends_on=["t1"]), TWO["tasks"][1]]}, "depends_on"),
    ({"tasks": [TWO["tasks"][0], dict(TWO["tasks"][1], depends_on=["t3"])]}, "depends_on"),
    ({"tasks": [dict(TWO["tasks"][0], files=["../x.py"]), TWO["tasks"][1]]}, "file"),
    ({"tasks": [dict(TWO["tasks"][0], files=["/etc/passwd"]), TWO["tasks"][1]]}, "file"),
    ({"tasks": [TWO["tasks"][0], dict(TWO["tasks"][1], id="t1")]}, "id"),
    ({"tasks": [dict(TWO["tasks"][0], tier="trivial"), TWO["tasks"][1]]}, "tier"),
    ({"tasks": [dict(TWO["tasks"][0], id=f"t{i}") for i in range(9)]}, "at most 8"),
])
def test_invalid_lists_do_not_split(repo, body, reason):
    out = plan(repo, body)
    assert out["status"] == "no_split" and reason in out["reason"]

def test_standard_route_never_splits(repo):
    assert plan(repo, TWO, route="standard")["status"] == "no_split"

def test_tier_above_overall_is_capped(repo):
    body = {"tasks": [TWO["tasks"][0], dict(TWO["tasks"][1], tier="critical")]}
    out = plan(repo, body)
    assert out["tasks"][1]["tier"] == "complex" and "t2: critical capped at complex" in out["notes"]

def test_supercritical_caps_at_critical(repo):
    body = {"tasks": [TWO["tasks"][0], dict(TWO["tasks"][1], tier="supercritical")]}
    # "supercritical" is not an allowed task tier: no split
    assert plan(repo, body, route="supercritical")["status"] == "no_split"
    body = {"tasks": [TWO["tasks"][0], dict(TWO["tasks"][1], tier="critical")]}
    assert plan(repo, body, route="supercritical")["tasks"][1]["tier"] == "critical"

def test_keyword_floor_raises_a_task(repo):
    goal = "store the password hash"
    assert classify(goal)["route"] == "critical"  # precondition: pick a goal the classifier floors
    out = plan(repo, {"tasks": [dict(TWO["tasks"][0], goal=goal), TWO["tasks"][1]]})
    assert out["tasks"][0]["tier"] == "critical" and "raised to critical" in out["notes"][0]

def test_long_parent_id_does_not_split(repo):
    assert plan(repo, TWO, task_id="p" * 62)["status"] == "no_split"

def test_unfinished_plan_is_not_replaced(repo):
    plan(repo, TWO)
    out = plan(repo, TWO)
    assert out["status"] == "failed" and "unfinished plan" in out["reason"]

def test_unreadable_plan_file_does_not_split(repo):
    code, raw = call("plan", "--task-id", "P1", "--task-route", "complex", "--plan", f"@{repo / 'missing.md'}")
    assert code == 0 and json.loads(raw)["status"] == "no_split"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `~/anaconda3/bin/python3 -m pytest tests/test_plan.py -q`
Expected: FAIL (argparse: invalid choice `plan`).

- [ ] **Step 3: Implement** `parse_tasks`, `validate_tasks`, `plan_root` and a `plan_create(args) -> dict` in `scripts/orchestrate.py`, plus the `plan` sub-parser (`--task-id` required, `--task-route` choices `ROUTES`, `--plan`, `--objective`; Task 2 adds `--next`, `--done`, `--model`) and its branch in `main` (the existing task-id check covers `--task-id`).
  - Validation order: routes below `complex` → no split; unreadable file or no list → `"no task list"`; count 1 → `"one task"`, more than 8 → `"at most 8 tasks"`; per task: `id` matches `t\d{1,2}` and is unique, `goal` a non-empty string, `tier` in the three allowed tiers, `type` absent or matching `[A-Za-z0-9_-]{1,32}`, each file a non-empty relative path whose parts contain no `..`, each `depends_on` entry an id earlier in the list, `<parent>.<id>` matches `TASK_ID_RE`. Then cap at `min(route, "critical")`, then the floor on `goal + " " + " ".join(files)`.
  - Brief per task, redacted: overall objective, `Your task (<id>, <tier>): <goal>`, files, `Done when: <acceptance or "the tests pass">`, the other tasks as `Not yours: <id>: <goal>`, and `Do only this task and leave the test suite passing.`
  - Refuse when `plan.json` exists with any `pending` task; replace a finished one (remove its `tasks/` briefs first).

- [ ] **Step 4: Run the tests to verify they pass**

Run: `~/anaconda3/bin/python3 -m pytest tests/test_plan.py tests/test_orchestrate.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/orchestrate.py tests/test_plan.py
git commit -m "Runner: plan validates an architect task list and writes a brief per task"
```

---

### Task 2: `plan --next`, and the models that wrote code

**Files:**
- Modify: `scripts/orchestrate.py` (`plan_next`, flags; `model` on fallback events in `step` and `_fix_pass`)
- Modify: `tests/test_plan.py`, `tests/test_orchestrate.py`

**Interfaces:**
- Consumes: Task 1's `plan_root`, `plan.json` layout, next object.
- Produces:
  - `plan --task-id <parent> --next [--done <tid> [--model <m> ...]]` → `{"status": "next", "task": <next object>, "done": [ids]}` or `{"status": "complete", "implementation_models": [...], "done": [ids]}`; `{"status": "failed", "reason": ...}` for no plan or an unknown `--done` id.
  - `--next` and `--plan` are mutually exclusive; `--done`/`--model` need `--next` (exit 2 otherwise).
  - Every `step` fallback event from an engine the runner ran gains `"model": <that run's model>` (the `--limited-engine` event has none: the caller knows the agent's model).

- [ ] **Step 1: Write the failing tests**

```python
def nxt(*extra, task_id="P1"):
    code, raw = call("plan", "--task-id", task_id, "--next", *extra)
    assert code == 0, raw
    return json.loads(raw)

def test_next_walks_in_order_and_completes(repo):
    plan(repo, TWO)
    assert nxt()["task"]["id"] == "t1"
    assert nxt("--done", "t1", "--model", "sonnet")["task"]["id"] == "t2"
    out = nxt("--done", "t2", "--model", "gpt-6.1-terra", "--model", "sonnet")
    assert out["status"] == "complete" and sorted(out["implementation_models"]) == ["gpt-6.1-terra", "sonnet"]

def test_next_is_idempotent(repo):
    plan(repo, TWO)
    assert nxt()["task"]["id"] == nxt()["task"]["id"] == "t1"
    nxt("--done", "t1", "--model", "sonnet")
    assert nxt("--done", "t1", "--model", "opus")["task"]["id"] == "t2"
    saved = json.loads((repo / ".claude/orchestrator/runs/P1/plan.json").read_text())
    assert saved["tasks"][0]["models"] == ["sonnet", "opus"] and saved["tasks"][1]["status"] == "pending"

def test_finished_plan_can_be_replaced(repo):
    plan(repo, TWO); nxt("--done", "t1"); nxt("--done", "t2")
    assert plan(repo, TWO)["status"] == "split"

def test_next_without_plan_or_with_unknown_task_fails(repo):
    assert nxt()["status"] == "failed"
    plan(repo, TWO)
    assert nxt("--done", "t7")["status"] == "failed"

def test_done_without_next_is_a_usage_error(repo):
    assert call("plan", "--task-id", "P1", "--done", "t1")[0] == 2
```

And in `tests/test_orchestrate.py`, extend the existing Codex-limit fallback test (or add `test_fallback_event_names_the_model`): after a fake-Codex limit, `out["fallback_events"][0]["model"] == "gpt-6.1-terra"`.

- [ ] **Step 2: Run to verify they fail**

Run: `~/anaconda3/bin/python3 -m pytest tests/test_plan.py tests/test_orchestrate.py -q`
Expected: FAIL (unknown `--next`; missing `model` key).

- [ ] **Step 3: Implement** `plan_next(args) -> dict`: load `plan.json` (missing → failed), apply `--done` (status `done`, models unioned in order), save atomically (write a temp file then `os.replace`), return the first `pending` task whose `depends_on` are all `done`, else `complete` with every task's models unioned in task order. Add `"model": routed["model"]` to the fallback events in the step loop and in `_fix_pass`.

- [ ] **Step 4: Run to verify they pass**

Run: `~/anaconda3/bin/python3 -m pytest tests/test_plan.py tests/test_orchestrate.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/orchestrate.py tests/test_plan.py tests/test_orchestrate.py
git commit -m "Runner: plan --next walks the task list; fallback events name their model"
```

---

### Task 3: `/smart-task` runs a split plan

**Files:**
- Modify: `workflows/smart-task.js`
- Modify: `tests/test_workflow.py`

**Interfaces:**
- Consumes: `plan --plan/--objective` and `plan --next --done --model` results (Tasks 1–2); `step` with `--task-route/--task-id/--parent-task-id/--task-type`.
- Produces: result object gains `tasks: [{id, tier, engine, model, tests}]` (empty when not split); every other field keeps its meaning (`implementation_*` describe the last task; `files_changed` is the union; `tests` the last run).

Structure (decided here; the workflow is plain JS with no filesystem access):
- A job record `{route, taskId, flags}`; `MAIN = {route: ROUTE, taskId: TASK_ID, flags: ROUTE_FLAGS}`. A task's job: route = its tier, taskId = `<TASK_ID>.<tid>`, flags = `--task-id <sub> --headless --permission-mode <m> --parent-task-id <TASK_ID>` plus `--task-type <type>` when the task has one (else the workflow's `TYPE`). `routeCmd`, `routeRole`, `runStep` and `writeHandoff` take an optional job (default `MAIN`) for `--task-route`/`--task-id` and their flags.
- `PLAN_SCHEMA` gains optional `tasks` (array of `{id, goal, tier (enum standard/complex/critical), type, files, depends_on, acceptance}`, required `id, goal, tier`). `plan()` keeps adding the text plan to `context`; it also writes the architect reply (Claude: `JSON.stringify(p)`; Codex/OpenRouter: `${s.log_dir}/answer.md`) and the objective to files and runs `orchestrate.py plan --task-id TASK_ID --task-route ROUTE --plan @… --objective @…`. A non-zero exit or any status other than `split` logs the reason and leaves today's flow. `plan()` called from the reroute branch (mid-implementation) never splits.
- Extract today's implementation loop and test/fix ladder into `async function implement(job, brief, first)` returning `{result, tests, engine, tier, stop}`; `first` is `{engine, tier}` for the unsplit run (today's `impl`) and `null` for a task (start with `runStep`, which routes; `agent` switches to Claude). For a task, `brief` is the brief file from the `plan` result: `runStep` gains `o.briefFile` (passed as `--brief @<quoted path>`, no heredoc), and `runClaude(tier, handoffPath, prompt)` uses the `agent` result's `prompt` (it points at the step's `brief.md`, a copy of the task brief). Unsplit: one call with `MAIN`, today's behavior unchanged (the existing workflow tests are the guard).
- In a task: an implementer `reroute` request, `blocked`, `paused`, a `failed` step, or tests still red after the ladder → return `stop(...)` naming the done tasks and the stopped one; the task stays pending. Escalation stays at the task's tier on another engine; the architecture-model escalation runs only for `MAIN`.
- After each task: `plan --next --done <tid>` with one `--model` per model that wrote code in it (the `writers` added during that task, including fallback events' `model`); `complete` → review, style and docs at `MAIN` with every recorded model, as today.

- [ ] **Step 1: Write the failing tests** in `tests/test_workflow.py` (Codex off so every task routes to Claude; `PLAN` is the existing constant):

```python
SPLIT = dict(PLAN, tasks=[
    {"id": "t1", "goal": "rename the helper", "tier": "standard", "files": ["app.py"], "depends_on": [], "acceptance": "tests pass"},
    {"id": "t2", "goal": "rework the scheduler", "tier": "complex", "files": ["app.py"], "depends_on": ["t1"], "acceptance": "tests pass"}])

def split_scenario(**agents):
    return {"task": "rework the scheduler and rename the helper",
            "args": {"classification": {"route": "complex", "reason": "test"}},
            "agents": dict({"scout": {"files": [], "impact": "x"}, "plan": SPLIT,
                            "implement:claude": [DONE, DONE], "review:claude": NO_FINDINGS}, **agents)}

def test_split_plan_runs_each_task_at_its_tier_then_one_review(repo, write_config):
    write_config({"engines": {"codex": False}})
    out = run(repo, split_scenario())
    impl = [c for c in out["calls"] if c["label"] == "implement:claude"]
    assert [c["effort"] for c in impl] == ["medium", "high"]  # standard row, then complex row
    assert ".t1/" in impl[0]["prompt"] and ".t2/" in impl[1]["prompt"]  # each points at its own step's brief.md
    brief = next((repo / ".claude/orchestrator/runs").glob("*.t1/*-implementation/brief.md")).read_text()
    assert "rename the helper" in brief and "Not yours: t2" in brief
    assert labels(out["calls"]).count("review:claude") == 1
    assert [(t["id"], t["tier"]) for t in out["result"]["tasks"]] == [("t1", "standard"), ("t2", "complex")]
    saved = json.loads((repo / ".claude/orchestrator/runs" / out["result"]["task_id"] / "plan.json").read_text())
    assert [t["status"] for t in saved["tasks"]] == ["done", "done"]
    assert any("--task-id" in c["command"] and ".t1" in c["command"] for c in out["calls"] if c["kind"] == "bash")

def test_split_task_with_red_tests_stops_before_the_next(repo, write_config):
    write_config({"engines": {"codex": False}, "commands": {"test": "false"}})
    out = run(repo, split_scenario(**{"implement:claude": [DONE, DONE, DONE]}))
    impl = [c for c in out["calls"] if c["label"] == "implement:claude"]
    assert impl and not any(".t2/" in c["prompt"] for c in impl)  # t2 never ran
    assert "review:claude" not in labels(out["calls"]) and out["result"]["requires_human_review"]
    saved = json.loads(next((repo / ".claude/orchestrator/runs").glob("*/plan.json")).read_text())
    assert saved["tasks"][0]["status"] == "pending"

def test_one_task_plan_runs_as_today(repo, write_config):
    write_config({"engines": {"codex": False}})
    out = run(repo, split_scenario(plan=dict(PLAN, tasks=SPLIT["tasks"][:1]), **{"implement:claude": [DONE]}))
    assert labels(out["calls"]).count("implement:claude") == 1 and out["result"]["tasks"] == []
```

If the default config's standard/complex implementer efforts differ from `medium`/`high`, read them from `templates/orchestrator.config.json` and assert those instead.

- [ ] **Step 2: Run to verify they fail**

Run: `~/anaconda3/bin/python3 -m pytest tests/test_workflow.py -q -k "split or one_task_plan"`
Expected: FAIL (one implementation call; no `tasks` in the result).

- [ ] **Step 3: Implement** the structure above in `workflows/smart-task.js`.

- [ ] **Step 4: Run the whole workflow suite**

Run: `~/anaconda3/bin/python3 -m pytest tests/test_workflow.py -q`
Expected: PASS (every existing scenario unchanged, plus the three new ones).

- [ ] **Step 5: Commit**

```bash
git add workflows/smart-task.js tests/test_workflow.py
git commit -m "smart-task: run a split architect plan task by task, then review once"
```

---

### Task 4: Architect format, session guidance, docs, version

**Files:**
- Modify: `agents/architect.md`, `skills/cost-aware-orchestration/SKILL.md` (step 8), `skills/cost-aware-orchestration/references/routing-policy.md`, `hooks/scripts/inject_orchestration_context.py`, `README.md`, `docs/AI_CONTEXT.md`, `.claude-plugin/plugin.json`
- Test: `tests/test_hooks.py` (or whichever file holds the hook budget test; find it with `grep -rn 2400 tests`)

**Interfaces:**
- Consumes: the CLI of Tasks 1–2.
- Produces: user-facing guidance only.

- [ ] **Step 1: Write the failing test**: the hook text names the plan runner.

```python
def test_hook_names_the_plan_runner(...):  # same fixture style as the budget test
    assert "orchestrate.py plan" in context_text
```

- [ ] **Step 2: Run to verify it fails**

Run: `~/anaconda3/bin/python3 -m pytest tests -q -k "plan_runner or budget"`
Expected: FAIL on the new test only.

- [ ] **Step 3: Write the guidance**
  - `agents/architect.md`: the Return list gains "6. `tasks`: JSON `{"tasks": [{id, goal, tier, type, files, depends_on, acceptance}]}`" with the spec's architect rules verbatim (split only where a part is clearly cheaper or stands on its own, else one task; at most 8; every task leaves the tests passing; tier `standard`/`complex`/`critical`, never above the overall tier, supercritical at most `critical`; `files` guide, not enforced). The supercritical paragraph points at the same format.
  - SKILL.md step 8: save the architect reply to a file (Write tool); run `orchestrate.py plan --task-id <id> --task-route <route> --plan @<file> --objective @<brief>`; on `split`, per task: one line to the user, `step --role implementation --task-route <tier> --task-id <sub_task_id> --parent-task-id <id> [--task-type <type>] --brief @<brief>`, `tests --task-id <sub_task_id>` after a Claude task, then `plan --task-id <id> --next --done <tid> --model <m>…` (the result's `model` plus each fallback event's `model`; the agent's model for Claude); a stopped task: ask the owner; `complete`: review and style at the overall route with one `--implementation-model` per `implementation_models`, fixes at the overall tier, docs last. `no_split`: as today. Re-tiering a whole task keeps "never downgrade critical"; only split tasks may sit lower.
  - routing-policy.md: a short "Split plans" section with the same rules.
  - Hook: replace "Multi-task plans: one --task-id per task." with "Multi-task plans: one --task-id per task; architect task lists: orchestrate.py plan, then step per task." (keep within budget).
  - README and `docs/AI_CONTEXT.md`: one paragraph on `plan`; `plugin.json` `0.19.0`.

- [ ] **Step 4: Run the full verification**

Run: `~/anaconda3/bin/python3 -m pytest -q && ruff check . && shellcheck scripts/*.sh`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add agents/architect.md skills README.md docs/AI_CONTEXT.md hooks .claude-plugin/plugin.json tests
git commit -m "Document split plans; architect returns a task list; version 0.19.0"
```
