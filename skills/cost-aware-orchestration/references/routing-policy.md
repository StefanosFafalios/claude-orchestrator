# Routing policy

`scripts/route_engine.py` implements this table. It is model-centric: `models` is a catalog
of canonical models (capability score, name per engine), and `routing` lists, per role and
route, ranked models with an effort. Every listed model is sufficient for its route; each
engine uses the highest-ranked one it can serve. The same model reached through two engines
is still one model, so a constrained engine's work can move to another engine that serves
the same model with no loss of quality.
Rows may contain type sub-rows; for a clear type state `route=<tier>/<type>` and pass
`--task-type <type>`. Unknown types use the tier row, and the reviewer capability and
different-model rules apply unchanged.

## Engine states

| State | Meaning |
|---|---|
| `healthy` | No known quota restriction. |
| `near_limit` | Remaining quota below `thresholds.near_limit_pct` (default 25%). |
| `limited` | The engine reported a usage/quota limit (wrapper exit code 42). For OpenRouter, also account credits left below `openrouter.budget.per_run_usd` (when a management key file is configured). |

The engines are `claude`, `codex` and `openrouter`. An engine disabled in `engines` is treated as unavailable. "Constrained" means
`near_limit` or `limited`.

## Task routes

| Route | Typical work | Model / effort |
|---|---|---|
| trivial | lookup, typo, rename, formatting, one-file edit, explanation | cheapest model in the trivial row / low |
| standard | feature work, tests, docs, focused refactor | sonnet / medium |
| complex | multi-file investigation, debugging, architecture, unknown root cause | sonnet / high; opus / high plans and reviews |
| critical | production, security, migrations, auth/payment changes, irreversible or high blast-radius work | sonnet / high; opus / high plans and reviews |
| supercritical | needs frontier reasoning beyond known solutions: novel algorithms, proofs, root causes that defeated a critical attempt | opus / xhigh plans and reviews (fallbacks: fable, then gpt-6.3-astra, / medium); user-named effort overrides |

## Re-tiering

The model classifies with the full conversation and rubric. The hook supplies per-tier
routes and a keyword safety floor covering only the literal prompt text; never choose below
that floor. When OpenRouter is set up, healthy and within budget, a cheap model on the
`routing.decider` row classifies the prompt first (`decide_route.py`, clamped to the keyword
floor; a `supercritical` answer below `decider.min_confidence`, default 0.9, becomes `critical` with the
suggestion in its reason, without a question). The decider may be a chat model or a `"decisions"` model (`models.<id>.api`); both return the same route, confidence and alternative. It sees only the prompt, so its route is a further floor: the session model raises it
from conversation context, never lowers it, and an approval keeps the approved tier. Its exit 3
on any failure returns classification to the session model; a Jev answer that is unusable, or an HTTP 400 or 404 from its endpoint, also asks the owner to open a GitHub issue on the plugin's repository (`https://github.com/StefanosFafalios/claude-orchestrator/issues`). When it reports `ask: true`
(confidence below `decider.min_confidence`), the session asks the user to choose between its
`route` and `alternative`.
The dispatch guard does not check architect tier; the rows guide architect use.
Once per task, the scout may propose
any route or the implementer may propose one step up or down for a clear mismatch.
Never downgrade critical. The main model switches to the new row and carries finished
work over via a handoff; complex work uses an architect if unclear, critical work always
does. When routing a separate plan task, rerun `route_engine.py` for its new route and
pass the implementer's model as `--implementation-model`. A re-tier is not a quota fallback and does not use up the
other engine's fallback attempt. Applied re-tiers are listed in `reroute_events`.

## Supercritical

A task becomes supercritical without asking: the session raises it from context, the decider is
confident (see Re-tiering), or a critical task stays red after its fix ladder (see Test gate).
Opus only reasons, maps the task into sub-tasks (each at most `critical`, each
routed and implemented on its own tier) and reviews the result; it never implements
(supercritical implementation uses the `critical` row). It keeps critical's safeguards (architect required,
never downgraded, human review when engines are constrained). Effort defaults to the
row's (`xhigh` for Opus, `medium` for the fallback models); an effort the user names with `engine_state.py set-effort` overrides it for that task and
its descendants. Configurations with an opt-in `ask` row retain the ask flow.

Effort precedence: a user-named supercritical effort, then the `ask` flow, then the row's
optional `model_effort` entry for the picked model, then the row's `effort`. A user-named
effort covers only the supercritical review and architecture rows; there it applies to whichever model the
row picks, including a fallback from Opus.

## Implementation

Among usable engines (enabled, and a listed model resolves on them) that are `healthy`, the task hash picks one with probability proportional to
headroom (`balance.routes`: standard, complex); other routes use the home engine.
Only Claude and Codex take part: OpenRouter is never picked without the owner's yes. When no
subscription engine serves the row, or all that do are at or below `thresholds.openrouter_ask_pct`
(5%) remaining, the result carries `openrouter_offer`; ask the owner, and on yes run
`engine_state.py approve-openrouter --task-id <id>` (valid 12 hours) and route again (approvals cover sub-tasks via
`--parent-task-id`). No offer while an OpenRouter run is paused over budget, nor for a row a
subscription serves when every such engine has `fallback.<engine>_to_openrouter: false`. A task's yes never covers its reviewers (main or style): a review offer is always its own
question, approved with `--role review`. Headless routes never offer.
A `near_limit` or `limited` engine is skipped while a healthy candidate exists. If every
candidate is constrained, use the one with the most remaining quota, one atomic task, human
review. If none is usable: `engine: none`, human review.

Headroom = remaining % − `thresholds.near_limit_pct`. For OpenRouter, remaining % is its
budget pacing: the monthly key limit is the hard cap, and daily/weekly caps (yearly allowance
× 3/365 and × 2/52) pace spend. `fallback.<src>_to_<dst>: false` stops work moving from
`src` to `dst`. Critical implementation lists only sonnet, so it never
moves to a weaker model and leaves opus free to review: while Claude is limited it runs on another
engine only when that engine serves the same model (OpenRouter's `anthropic/claude-sonnet-…`),
else it stops with `engine: none` and human review.

Codex without Claude: gpt-6.2-sol writes standard and complex work. gpt-6.1-terra reviews standard work and a
human checks it; complex work has no model reviewer, so a human reviews. Critical work has no implementer.

## Test gate

On a test failure: one fix pass on the same engine with only the failing output, then
one escalation to another engine at the same route (or the architecture model when no
other engine can take it), then stop and ask. The review that follows excludes every model
that wrote code.

A critical task still red after this ladder is handed off and rerun once as `supercritical`, without
asking; if that also fails, stop and ask. Every other tier, and any sub-task of a split plan, still
stops and asks. `/smart-task` stops and reports; the session applies the rule and runs the rerun
inline, not through `/smart-task` (its handoff path skips the plan):

- Order: the architecture step at `supercritical` with the failure output in the brief, then
  implementation, tests and review.
- The review passes every model that wrote code in the failed run as `--implementation-model` (from a
  workflow result: `writers`). If Opus was one of them, which is usual because the critical ladder tiers up to
  it when no other engine serves Sonnet, no Claude model can review. Astra, or Fable after a yes, may, but both score more than 4 points
  below Opus, so a human also checks.
- At `supercritical` there is no tier-up to Opus in the fix ladder: one fix pass, another engine if one
  serves the row, then stop and ask. Opus stays free to review unless it wrote in the failed run.

## Review

The reviewer is chosen by capability, not by engine: the first model in the route's
row (rows are ordered cheapest first) that is at least as capable as the implementer's model (`--implementation-model`), or within
4 points of it when the row holds nothing stronger (a weaker one is flagged for a human check),
on whichever engine can serve it, using the same headroom and constrained rules as
implementation. Same-model safeguard: a model that implemented (any engine), including a
fix-pass escalation or a fallback model, is skipped; pass each as a repeated
`--implementation-model`, and the reviewer must be at least as capable as the strongest. Trivial tasks get no model review: the tests and lint gate them. Supercritical review uses
Opus, which never implements at that tier. Claude reviews run as the `reviewer` agent; Codex and OpenRouter
reviews run inside `orchestrate.py step --role review`, which builds the request and returns findings.

With `review.split` (default true) the main review covers correctness, efficiency and
security; `--role style_review` adds a `style-reviewer` pass (the `routing.style_review`
row, cheapest first at low effort) for standards, best-practice and reduction. It is
skipped for trivial tasks, when `review.split` is false (the main review then covers all
six categories) or when its routed engine is constrained. Off Claude it runs through
`orchestrate.py step --role style_review`; exit 42 marks that engine limited and re-routes.

## Scout

The first model in the scout row (cheapest first, except gpt-6.1-terra before gpt-6-luna, which is too weak at low
effort; the trivial, style review and docs rows do the same), low effort, on the first healthy engine that serves one;
off Claude it runs read-only through the engine's wrapper. A constrained pick (one atomic
task, human review) is skipped rather than spending scarce quota. Trivial tasks get no scout.

## Research

When the decider flags `needs_research` on a nontrivial task (or the architect's plan asks for it),
`--role research` picks the cheapest healthy model that can search the web: Claude's `researcher`
agent, Codex read-only with `CODEX_SEARCH=1`, or OpenRouter through `research_run.py` (the Perplexity
`sonar` models). OpenRouter only ever receives a generic, redacted question, never the task text;
without one it is skipped. Only the Claude architect can request research from its plan; wrapper-based architects cannot. Non-search models on OpenRouter research use OpenRouter's web plugin (small per-request search fee). Exit 42 marks the engine limited and re-routes; any other failure
continues without research. A config without `routing.research` never researches. The `Cost:` line
a research report prints is not written to the cached spend snapshot, so the cap check can lag until
the next `/key` refresh (several deep-research calls in a row can overshoot a cap).

## Docs

Last, once a nontrivial task passed its tests and review without needing a human (and
`docs_sync.doc_updater` is not `false`), `--role docs` (the `style_review` models and effort when the config has no `docs` row)
runs `doc-updater`: it checks whether the change altered behavior, commands, paths,
conventions or workflows that the AI instruction docs (`AI_CONTEXT.md`, `CLAUDE.md`,
`AGENTS.md`, project skills and agents) describe, and makes the smallest accurate edit or
none. Off Claude it runs through the engine's wrapper with `workspace-write` and the agent's
rules in the prompt; exit 42 marks that engine limited and re-routes; exit 43 asks a human.
A constrained pick is skipped.

## Architecture

Claude first while healthy: sonnet / high for trivial and standard (used only to escalate a
failed fix), opus / high for complex and critical, opus / xhigh for supercritical.
Claude constrained and another engine usable: that engine.
Claude near limit and the others limited: Claude keeps the row's model and effort, with human review.

## Split plans

An architect reply with more than one task (`tasks`, see `agents/architect.md`) goes through
`orchestrate.py plan`, which validates it (at most 8 tasks, ids `t1`..., dependencies on earlier
tasks only, relative file paths), caps each tier at the overall tier (supercritical: `critical`)
and raises it to the keyword floor of its goal and files (the floor wins over the cap). Anything
invalid, or a single task: no split. Tasks run one after another as `<id>.<tid>` with
`--parent-task-id <id>` (OpenRouter approvals and supercritical effort carry over), each at its own
tier; a task that stays red, fails, blocks or pauses stops the run for the owner. One review and
one style review at the overall tier (or the highest task tier, when the floor raised one above it)
check the whole change, by a reviewer at least as capable as every model that wrote code. A whole-task re-tier still never goes down from critical.

## Fallback

1. The wrappers exit 42 only on usage-limit messages. Authentication, permission,
   network and ordinary tool errors exit 1 and are never handed off.
2. On 42 (or 44): `orchestrate.py step` marks the engine, writes a handoff with completed and
   remaining work, re-routes with that engine excluded and runs the next one; a Claude agent
   that hit its limit is handed over with `--limited-engine claude`.
3. The replacement engine receives the handoff, never the original broad prompt. The
   handoff's `## Do not redo` section lists completed work.
4. Each engine is tried at most once per task. If all hit limits, stop and ask the human.
5. Handoffs live in the step's `log_dir` under `.claude/orchestrator/runs/<task-id>/` (the
   session's own ones in `.claude/orchestrator/handoffs/<task-id>.md`); rerunning with the
   handoff resumes from where the previous engine stopped.

## Pause on overspend (exit 43)

If an OpenRouter run exceeds its daily or weekly cap, the runner suspends it, records the
window, spend vs cap and task in `.claude/orchestrator/openrouter-runs/<run-id>/paused.json`
and exits 43 (`OPENROUTER_PAUSED <run-id>`). 43 is not a limit and triggers no fallback:
the main session tells the user and asks continue (`openrouter_run.py --resume <run-id>`)
or stop (`--stop <run-id>`, remaining work goes through a handoff). The step in flight at
pause time may still bill. The key's monthly limit remains the hard server-side cap.
