# Claude 5.6 Routing Implementation Plan

> **For agentic workers:** Execute through this repo's orchestration skill on the **critical** route, one
> `--task-id` per task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Route on the measured Claude 5.6 scores: Sonnet writes, Opus plans and reviews, and supercritical starts
automatically.

**Architecture:** Mostly config: new scores and rows in the shipped template. One code change: `decide_route.py`
replaces its supercritical cap with a confidence check. The failed-critical rule is session policy text.

**Tech Stack:** Python standard library, pytest, JSON config, Markdown.

**Spec:** `docs/superpowers/specs/2026-12-24-claude-5-6-routing-design.md`

## Global Constraints

- Scores: `opus` 104, `sonnet` 98. No other score changes.
- Fable and Astra: supercritical rows only, at `medium`, never implementing.
- `SIMILAR_POINTS` stays 4; `route_engine.py` logic does not change (comments may).
- Python 3.8+ compatible, standard library only. No paid model calls.
- Work on branch `claude-5-6-routing` from `dev`. **Do not commit, push or open a PR until the owner asks.**
- Leave dated history alone: old decision-log entries, `docs/superpowers/` files, released changelog sections.
- Run pytest with `--basetemp` outside `/tmp`, and run test files in parallel parts.

## Review Focus

1. The decider says supercritical but gives no usable confidence: the task runs as critical, with no question (Task 2).
2. A security prompt that the decider confidently calls supercritical: stays supercritical, not pulled down to the
   critical keyword floor (Task 2).
3. Claude is limited: supercritical review offers a paid model (Opus, then Fable) and waits for a yes; it never starts it (Task 1).
4. A project pins Opus as its critical writer: another model reviews and a human is flagged (Task 1).
5. A Codex account without Terra: cheap roles still get Luna (Task 1).

---

### Task 1: Scores and rows

**Files:**
- Modify: `templates/orchestrator.config.json`
- Test: `tests/test_route_engine.py`

**Interfaces:**
- Produces: the shipped rows Tasks 2 and 3 describe. No new functions.

- [ ] **Step 1: Update the tests that pin the old rules**

  - `test_shipped_top_models_only_in_supercritical_rows`: both supercritical rows equal
    `["opus", "fable", "gpt-6.3-astra"]`, and `model_effort == {"opus": "xhigh"}`.
  - `test_shipped_critical_implementation_stays_on_near_limit_claude`: expect `("claude", "sonnet")`.
  - Rename `..._moves_to_opus_on_openrouter` to `..._moves_to_sonnet_on_openrouter`: expect
    `anthropic/claude-sonnet-5.6` and canonical `sonnet`.
  - `test_shipped_review_rows_cover_every_implementer`: remove the accepted gap `("claude", "opus", "supercritical")`,
    which no longer occurs, and correct the docstring.
  - Stale text only: the comment at `:165` ("lacks gpt-6.1-terra") names `gpt-6.2-sol`; the docstring at `:154`.

- [ ] **Step 2: Add the new tests**, using the existing `shipped_config`, `state` and `write_models` helpers

```python
@pytest.mark.parametrize("task_route, effort", [("complex", "high"), ("critical", "high"), ("supercritical", "xhigh")])
def test_shipped_opus_reviews_sonnet_without_a_human(write_config, monkeypatch, task_route, effort):
    r = route("review", task_route, shipped_config(write_config, monkeypatch, False), state(), implementation_model="sonnet")
    assert (r["engine"], r["canonical_model"], r["effort"]) == ("claude", "opus", effort)
    assert r["requires_human_review"] is False


@pytest.mark.parametrize("role", ["review", "architecture"])
def test_shipped_supercritical_offers_opus_first_when_claude_is_limited(write_config, monkeypatch, role):
    r = route(role, "supercritical", shipped_config(write_config, monkeypatch, True),
              state(claude="limited", claude_pct=0, codex="unavailable"), implementation_model="sonnet")
    assert (r["engine"], r["openrouter_offer"]["model"]) == ("none", "anthropic/claude-opus-5.6")
    assert r["openrouter_offer"]["effort"] == "xhigh"


def test_shipped_supercritical_review_offers_fable_only_without_opus(write_config, monkeypatch):
    config = shipped_config(write_config, monkeypatch, True)
    config["models"]["opus"]["engines"].pop("openrouter")
    r = route("review", "supercritical", config, state(claude="limited", claude_pct=0, codex="unavailable"),
              implementation_model="sonnet")
    assert r["engine"] == "none"
    assert r["openrouter_offer"]["model"] == "anthropic/claude-fable-5.2"


def test_shipped_opus_writer_flags_a_human(write_config, monkeypatch):
    r = route("review", "critical", shipped_config(write_config, monkeypatch, False), state(), implementation_model="opus")
    assert r["canonical_model"] == "sonnet" and r["requires_human_review"] is True


def test_shipped_supercritical_review_after_sonnet_and_opus_wrote(write_config, monkeypatch):
    """A failed critical run that escalated to Opus leaves no Claude reviewer: a human reviews."""
    r = route("review", "supercritical", shipped_config(write_config, monkeypatch, False), state(codex="unavailable"),
              implementation_model=["sonnet", "opus"])
    assert (r["engine"], r["requires_human_review"]) == ("none", True)


@pytest.mark.parametrize("slugs, model", [(("gpt-6-luna",), "gpt-6-luna"), (("gpt-6-luna", "gpt-6.1-terra"), "gpt-6.1-terra")])
def test_shipped_cheap_roles_prefer_terra_then_luna(write_config, monkeypatch, usage_files, slugs, model):
    write_models(usage_files, *slugs)
    config = shipped_config(write_config, monkeypatch, False)
    r = route("scout", "standard", config, state(claude="limited", claude_pct=0))
    assert (r["engine"], r["canonical_model"]) == ("codex", model)
```

  In real use, Opus on OpenRouter is offered before Fable; the Fable test removes it to prove the last resort.

- [ ] **Step 3: Run them.** `pytest tests/test_route_engine.py -q --basetemp=$HOME/.cache/orch-t1`.
  Expected: the changed and new row tests fail.
- [ ] **Step 4: Edit the template** to the spec's "Routing changes" table and the two scores; set
  `map_meta.reviewed` to `2026-12-24`. Keep the Gemini `models` entries.
- [ ] **Step 5: Rerun Step 3.** Expected: all pass.

### Task 2: Automatic supercritical

**Files:**
- Modify: `scripts/decide_route.py` (the cap block in `decide`), `scripts/classify_task.py` (`TIERS`)
- Modify: `skills/cost-aware-orchestration/SKILL.md` (steps 8 and 11),
  `skills/cost-aware-orchestration/references/routing-policy.md` (Re-tiering, Supercritical, Test gate)
- Test: `tests/test_decide_confidence.py`, and the `decide_route` and `classify_task` tests that pin old values

**Interfaces:**
- Produces: `decide()` keeps its result shape; `route` may now be `"supercritical"`, always with
  `alternative: None, ask: False`.

- [ ] **Step 1: Write the failing test**

```python
@pytest.mark.parametrize("confidence, prompt, route", [
    (0.9, "add a button", "supercritical"),
    (0.95, "drop the users table", "supercritical"),  # above the critical keyword floor
    (0.89, "add a button", "critical"),
    (None, "add a button", "critical"),
])
def test_supercritical_needs_confidence(project, write_config, monkeypatch, fake_openrouter, confidence, prompt, route):
    enable_decider(write_config, monkeypatch)
    answer_with(fake_openrouter, route="supercritical", confidence=confidence, alternative="complex")
    result = json.loads(decide(project, prompt)[1])
    assert (result["route"], result["alternative"], result["ask"]) == (route, None, False)
    assert ("suggests supercritical" in result["reason"]) is (route == "critical")
```

- [ ] **Step 2: Run it.** `pytest tests/test_decide_confidence.py -q`. Expected: the 0.9 and 0.95 cases fail.
- [ ] **Step 3: Implement.** Compare with the same `decider.min_confidence` value the `ask` line reads. A
  `supercritical` alternative is still clamped to critical. Skip the "suggests supercritical" note
  when the route stands. Fix the stale text too: the module docstring (lines 5-7), the comments above the cap and near
  line 183, and the docstring at `tests/test_decide_route.py:54`.
- [ ] **Step 4: Set `TIERS["critical"]` to `("sonnet", "high")`** and update `tests/test_classify_task.py:43` to `"sonnet"`.
- [ ] **Step 5: Add the failed-critical rule** to `SKILL.md` step 11 and the policy's Test gate, in these words:
  "A critical task still red after this ladder is handed off and rerun once as `supercritical`, without asking; if that
  also fails, stop and ask." State that `/smart-task` stops and reports, and the session applies the rule. Keep the
  existing stop-and-ask rule for every other tier and for sub-tasks of a split plan. Also state:
  - The session runs the rerun inline, not through `/smart-task` (its handoff path skips the plan). Order: architecture
    step at `supercritical` with the failure output in the brief, then implementation, tests, review.
  - Its review passes every model that wrote code in the failed run as `--implementation-model` (from a workflow
    result: `writers`). If Opus was one of them, no Claude
    model can review. Astra, or Fable after a yes, may, but both score more than 4 points below Opus, so a human also checks.
  - At `supercritical` there is no tier-up to Opus in the fix ladder: one fix pass, another engine if one serves the
    row, then stop and ask. This keeps Opus free to review.
  - `SKILL.md` step 4: always pass the returned `effort` when launching an agent.
- [ ] **Step 6: Run** `pytest tests/test_decide_confidence.py tests/test_decide_route.py tests/test_classify_task.py tests/test_hooks.py -q`
  (use the classifier test file's real name). Expected: all pass.

### Task 3: Docs, rules and release

**Files:**
- Modify: `README.md`, `docs/AI_CONTEXT.md`, `skills/cost-aware-orchestration/references/routing-policy.md`,
  `skills/cost-aware-orchestration/SKILL.md`, `agents/architect.md`, `commands/smart-task.md`
- Modify: `.agents/skills/review-models/SKILL.md`, `composite.md` (rule 8), `decision-log.md` (append)
- Modify: `CHANGELOG.md`, `.claude-plugin/plugin.json` (0.32.0), stale comments in `scripts/route_engine.py` and
  `workflows/smart-task.js`

- [ ] **Step 1: Make every statement match Tasks 1 and 2.** Find them with
  `grep -nEi "fable|top model|astra|luna|gemini-4|terra|opus|strongest|supercritical|never above|capped at|lists a Codex"` over the files above (README's "headless runs stop
  and ask for an effort first" is wrong for the default rows already). These facts must be right wherever they appear:
  - Supercritical: Opus at xhigh plans and reviews, on the Claude subscription; Fable then Astra at medium are
    fallbacks. A Claude-only setup no longer waits for a human review (README tables, tier text, troubleshooting row).
  - Critical: Sonnet writes, Opus reviews. While Claude is out, OpenRouter offers Sonnet.
  - The decider may return supercritical at or above `decider.min_confidence`.
  - Codex-only: Sol writes standard work, Terra reviews it and a human checks.
- [ ] **Step 2: Update the review-models rules.** Rule 8 and the skill's Fit section: Opus first, then Fable, then
  Astra. Record the Terra-before-Luna exception to cheapest-first, and remove the accepted Claude-only supercritical gap.
  In `composite.md`, replace the Opus 5.5 worked check with Opus 5.6 (65/62 and 70.30/68.18 give 104). In the skill, the
  shipped Opus supercritical exception becomes `xhigh`, citing the per-effort table.
- [ ] **Step 3: Append the decision-log entry**, dated 2026-12-24: both raw results per model with sources, the
  composites, the per-effort table from the spec, each row change with its reason, the owner's approvals, "Spend: none".
- [ ] **Step 4: Changelog and version.** Add `0.32.0 - 2026-12-24` with the routing changes, the automatic supercritical
  rule and the Codex-only change. Add upgrade notes: run `engine_state.py status` and remove pinned `implementation`,
  `review` and `architecture` rows and copied `models` scores; to lower Opus's supercritical effort set
  `model_effort: {"opus": "<effort>"}`; opted-in `ask` rows may now ask or stop when the decider picks the tier. Set `plugin.json` to `0.32.0`.
- [ ] **Step 5: Verify.** Full pytest in parallel parts, `ruff check .`, `shellcheck scripts/*.sh`,
  `python3 scripts/docs_check.py report`. Expected: all pass, and every listed doc fixed or reported
  "verified unchanged".
- [ ] **Step 6: Review.** One critical-tier review and one style review over the whole diff, passing every model that
  wrote code. Fix findings, rerun Step 5, then ask the owner about committing.
