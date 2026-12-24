# Claude 5.6 routing design

Opus 5.6 and Sonnet 5.6 now have two independent benchmark results each, so their held 5.5 scores can be replaced.
The new scores change who should write, plan and review.

## Intent

Match each tier to the models' measured quality and cost at the effort the plugin runs them at, and keep every
review done by a model at least as capable as the writer.

## Evidence (read 2026-12-24)

Scores, by the unchanged method in `.agents/skills/review-models/composite.md`:

| Model | Intelligence Index (ref 62) | Terminal-Bench 4.1 official (ref 68.18) | Score |
|---|---|---|---|
| `opus` (5.6) | 65 | 70.30 | 93 → **104** |
| `sonnet` (5.6) | 59 | 69.39 | 89 → **98** |

Artificial Analysis publishes the index and its cost per task for each effort level:

| Model / effort | Index | Cost per task |
|---|---|---|
| Opus 5.6 high / medium | 61.2 / 58.9 | $2.20 / $1.62 |
| Sonnet 5.6 high / medium | 54.2 / 49.1 | $1.43 / $0.74 |
| Fable 5.2 medium | 53.6 | $4.58 |
| GPT-6.3 Astra medium | 53.7 | $1.21 |
| GPT-6.2 Sol high / medium | 51.1 / 47.9 | $0.65 / $0.47 |
| GPT-6.1 Terra medium / low | 33.7 / 25.0 | $0.20 / $0.08 |
| Gemini 4 Carbon high / medium | 55.3 / 53.5 | $8.75 / $7.45 |
| Gemini 4 Hydrogen medium | 36.4 | $0.95 |
| Haiku 5.5 low | 17.2 | $0.18 |
| GPT-6 Luna low | 8.9 | $0.01 |

Sources: https://artificialanalysis.ai/leaderboards/models, https://benchlm.ai/benchmarks/terminalBench2.
Costs are API prices; subscription quota may drain differently.

## Approaches

1. **Sonnet writes, Opus plans and reviews (picked by the owner).** The reviewer is always the stronger model and
   the 4-point review tolerance stays. The first draft of critical work comes from the second-best model.
2. **Opus writes, Sonnet reviews.** Stronger draft, weaker reviewer; the tolerance must rise from 4 to 6.
3. **New scores only.** Rejected: every complex or critical task Opus writes would need a human review.

## Routing changes

Only these rows of `templates/orchestrator.config.json` change. Order matters: the first available model wins.

| Row | Models | Effort |
|---|---|---|
| implementation.standard | sonnet, gpt-6.2-sol | medium |
| implementation.complex | sonnet, gpt-6.2-sol | high |
| implementation.critical (also used by supercritical) | sonnet | high |
| review.standard | gpt-6.1-terra, sonnet, gpt-6.2-sol, opus | medium |
| review.complex, review.critical | sonnet, gpt-6.2-sol, opus | high |
| review.supercritical, architecture.supercritical | opus, fable, gpt-6.3-astra | medium, opus at xhigh |
| implementation.trivial; scout, style_review and docs (all routes) | current list, with gpt-6.1-terra inserted before gpt-6-luna | low |

- Terra goes ahead of the cheaper Luna because Luna at low effort is not sufficient (index 8.9). This is an
  exception to cheapest-first, to be recorded in the decision log. Luna stays last for accounts that have no Terra.
- Terra stays in review.standard so a Codex-only setup still gets a first-pass review of Sol's work.
- Gemini leaves the implementation and review rows. Its `models` entries stay, so project configs that name it
  keep working.

## Owner rules that change

- "Fable first" for supercritical planning and review becomes "Opus first, at xhigh; Fable, then Astra, as fallback".
- Unchanged: Fable and Astra appear only in supercritical rows, run at medium unless the user names an effort, and
  never implement. OpenRouter is still never used without a yes.

## Automatic supercritical

Opus is on the Claude subscription, so entering this tier no longer means a paid run. Today the session model may
already raise a task to supercritical, but `decide_route.py` caps the decider's answer at critical.

- **Decider:** a `supercritical` answer with confidence at or above `decider.min_confidence` (0.9) stands. Below that
  it becomes critical, with the suggestion in the reason, as today. It adds no question, except in projects that
  opted into an `ask` row.
- **Failed critical work:** when a critical task still fails its tests after the fix ladder, the session hands it off
  and reruns it once as supercritical before asking the user. This is a rule in the orchestration skill and
  `routing-policy.md`; the workflow still stops and reports, and the session applies the rule.
- **Reviewer:** the rerun's review counts every model that wrote code in the failed run. If Opus was one, Astra, or Fable
  after a yes, may review, but both score more than 4 points below Opus, so a human also checks. Opus never writes at supercritical, so it stays free to review.
- **Effort:** Opus runs at xhigh here. At high, supercritical would use the same models and efforts as critical.
  Xhigh scores 62.1 at $3.48 per task, against 61.2 at $2.20; max scores 65.2 at $11.54. A user-named effort still wins.
- **Limit:** in the 2026-12-19 test, the current decider (Jev) rated every supercritical prompt complex or critical.
  Lifting the cap may therefore rarely fire; the session's judgment and the failed-critical rule do most of the work.
  No keyword trigger is added, because keywords cannot tell a novel problem from a hard one.
- If Claude is limited and Codex cannot serve Astra, OpenRouter offers Opus first, then Fable. Either needs a yes.

## Behavior to expect

Checked by running the router on these rows in a scratch copy with healthy engines (with Opus at high, before the
supercritical effort became xhigh):

| Setup | Result |
|---|---|
| Claude, with or without Codex | Opus reviews Sonnet's work at every tier with no human gate, supercritical included |
| Codex only, standard | Sol writes; Terra reviews and a human checks. Today Terra writes and Sol reviews without a human |
| Codex only, complex | Sol writes; no model reviewer, so a human reviews |
| Codex only, critical | No implementer, as today |

- If a failed critical fix escalates from Sonnet to Opus, both have written code, so a human reviews. This follows
  from the escalation code; it was not run.
- With Claude limited, OpenRouter offers Sonnet for critical work, where it offered Opus.
- A Codex account may list only Luna models. Until Sol appears there, Claude does all standard and higher work, and the adaptive split has nothing to share.

## What the change touches

- `templates/orchestrator.config.json`: scores, rows, `map_meta.reviewed`.
- `tests/test_route_engine.py`: in the scratch copy 1003 tests passed and 3 failed, each pinning a rule changed here:
  `test_shipped_top_models_only_in_supercritical_rows`, `test_shipped_critical_implementation_stays_on_near_limit_claude`
  and `test_shipped_critical_implementation_moves_to_opus_on_openrouter`. Update them, and add a test that Opus
  reviews Sonnet's supercritical work without a human.
- `composite.md` rule 8 and the matching rules in the `review-models` skill; a dated `decision-log.md` entry.
- Text that describes the top model or the default rows: `README.md`, `docs/AI_CONTEXT.md`, `routing-policy.md`, the
  orchestration `SKILL.md`, `agents/architect.md`, and the comments and rubric strings in `route_engine.py`,
  `decide_route.py`, `classify_task.py` and `smart-task.js`.
- `scripts/decide_route.py`: the supercritical cap becomes the confidence check, with tests on both sides of 0.9 in
  `tests/test_decide_confidence.py`.
- `.claude-plugin/plugin.json`: 0.31.0 → 0.32.0.

`route_engine.py` logic does not change.

## Non-goals

- Scores per effort level. The single score still comes from max effort; revisit if a row picks wrongly because of it.
- Research and decider rows, the review tolerance, new models (such as Gemini 4 Neon), and paid smoke tests.
