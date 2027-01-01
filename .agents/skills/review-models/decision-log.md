# Model review decision log

Append one dated entry per review run, newest last: what changed in the capability map, the
evidence links (with dates), and the spend of the smoke tests.

## 2026-11-18: first evidence-based seed

Approved by the owner on 2026-11-18. The proposal itself was a local working file; its
evidence is reproduced below.

**Models.** Scores are now a composite: the mean, over the available benchmarks, of each
model's best result as a percentage of the best single-model result. Each model is taken at
its best (usually max-effort) configuration. The best single-model results used as 100:

- AA Intelligence Index: 64.56
- AA Coding Agent Index v2.1: 58.5
- Terminal-Bench 4.1: 65.76 (the multi-model "Copilot Fusion" at 71.21 is excluded)
- AA Terminal-Bench 4.0: 67.2
- AA FrontierCode 2.0: 49.1

Raw results ("–" = no published result):

| model | AA Intelligence Index | AA Coding Agent Index v2.1 | Terminal-Bench 4.1 | AA Terminal-Bench 4.0 | AA FrontierCode 2.0 | composite |
|---|---|---|---|---|---|---|
| Claude Fable 5.2 | 64.6 | 58.5 | 65.76 | 61.6 | 49.1 | 98 |
| GPT-6.2 Astra | 62.1 | – | – | 64.1 | 49.0 | 97 (3 sources) |
| Claude Opus 5.5 | 59.1 | 58.2 | 65.76 | 59.6 | 46.4 | 95 |
| Gemini 4 Carbon | 60.0 | 55.5 | 64.55 | 65.2 | 40.6 | 93 |
| Claude Sonnet 5.5 | 54.5 | 56.3 | 63.94 | 63.6 | 41.7 | 92 |
| GPT-6.2 Sol | 57.3 | – | – | 60.1 | 44.4 | 90 (3 sources) |
| GPT-6 Astra (removed) | 56.9 | 53.1 | 60.30 | – | – | 90 |
| GPT-6.1 Sol (removed) | 54.6 | 52.2 | 60.91 | – | – | 89 |
| Gemini 4 Hydrogen | 53.9 | 52.3 | 56.36 | 54.0 | 39.0 | 84 |
| GPT-6.1 Terra | 51.3 | 48.6 | 53.33 | 55.6 | 42.3 | 83 |
| Kimi K3.1 Pro (not added) | 46.5 | 48.6 | 59.70 | 67.2 | 25.5 | 80 |
| Claude Haiku 5.5 | 36.5 | 29.6 | 40.00 | 32.8 | 34.9 | 58 |
| Muse Ember (not added) | 36.0 | 39.7 | 30.61 | 40.9 | 27.2 | 57 |
| GLM-5.3 (not added) | 31.7 | 40.1 | 41.21 | 41.9 | 21.6 | 57 |
| DeepSeek V4.1 Flash 1017 | 32.6 | 36.8 | 38.48 | 33.8 | 28.5 | 56 |
| GLM-5.3-Flash (not added) | 27.8 | – | 36.97 | 32.8 | 17.6 | 46 |
| GPT-5.6 Terra (removed) | 32.3 | – | 21.52 | – | – | 41 (2 sources) |
| GPT-6 Luna | 27.9 | 25.9 | 15.15 | 12.6 | 25.2 | 36 |
| GPT-5.6 Luna (removed) | 23.8 | – | 17.58 | – | – | 32 (2 sources) |

Blended OpenRouter prices, (3 × prompt + completion) / 4 in $/Mtok, live catalog 2026-11-18:
fable 16, gpt-6.2-astra 16, opus 8, gemini-4-carbon 4, sonnet 4, gpt-6.2-sol 4,
gemini-4-hydrogen 3, gpt-6.1-terra 2, haiku 0.20, gpt-6-luna 0.20, deepseek-v4.1-flash 0.15.

| model | score (was) | engines |
|---|---|---|
| `fable` | 98 (95) | claude, openrouter `anthropic/claude-fable-5.2` |
| `gpt-6.2-astra` | 97 (new) | codex, openrouter `openai/gpt-6.2-astra` |
| `opus` | 95 (85) | claude, openrouter `anthropic/claude-opus-5.5` |
| `gemini-4-carbon` | 93 (new) | openrouter `google/gemini-4-carbon` |
| `sonnet` | 92 (70) | claude, openrouter `anthropic/claude-sonnet-5.5` |
| `gpt-6.2-sol` | 90 (new) | codex, openrouter `openai/gpt-6.2-sol` |
| `gemini-4-hydrogen` | 84 (new) | openrouter `google/gemini-4-hydrogen` |
| `gpt-6.1-terra` | 83 (72) | codex, openrouter `openai/gpt-6.1-terra` |
| `haiku` | 58 (40) | claude, openrouter `anthropic/claude-haiku-5.5` |
| `deepseek-v4.1-flash` | 56 (new) | openrouter `deepseek/deepseek-v4.1-flash-1017` |
| `gpt-6-luna` | 36 (55) | codex, openrouter `openai/gpt-6-luna` |

Removed: `gpt-6-astra` and `gpt-6.1-sol` (beaten on price and score by GPT-6.2 Astra/Sol),
`gpt-5.6-terra` and `gpt-5.6-luna` (below the quality bar; no Codex-only tails).
Considered and not added: Kimi K3.1 Pro, Muse Ember, GLM-5.3, GLM-5.3-Flash, Qwen4 Max,
Gemini 4 Argon, Grok 4.7, Muse Wonder, MiMo-V2.6-Pro (each beaten on price and score).

**Rows.** Every row is ordered cheapest-first by blended OpenRouter price, ties by higher
score. The router keeps review quality (a reviewer scores at least the implementer and is
never the same model), so review and architecture rows no longer go strongest-first. Each
review row holds a stronger, different reviewer for every model its implementation row can
pick on a Claude-only or Codex-only setup; this put `gpt-6.2-astra` at the end of
`review.standard`. The exception is Opus on Claude alone: only `fable` outranks it, and top
models stay in supercritical rows (effort asked), so that review falls back to the next-best
different model with human review.
Architecture for trivial/standard moved from Opus to Sonnet. Trivial tasks get no model
review, so `review.trivial`, `style_review.trivial` and `scout.trivial` were removed (nothing
routes to them).

**Owner calls.** Keep the Claude aliases `haiku`/`sonnet`/`opus` and re-run this review on
each Claude release (the OpenRouter slugs are pinned to 5.5). Gemini 4 Carbon uses
OpenRouter's live price ($2/$10, $4 blended), not Artificial Analysis's $4/$20. Trivial,
scout and style rows may go wholly to DeepSeek when OpenRouter is enabled; budget pacing
caps it.

**Evidence** (all retrieved 2026-11-18):

- Artificial Analysis Intelligence Index, Terminal-Bench 4.0, FrontierCode 2.0:
  https://artificialanalysis.ai/leaderboards/models; for models no longer listed as current,
  https://artificialanalysis.ai/models/gpt-6-astra, https://artificialanalysis.ai/models/gpt-6-1-sol,
  https://artificialanalysis.ai/models/gpt-5-6-terra, https://artificialanalysis.ai/models/gpt-5-6-luna
- Artificial Analysis Coding Agent Index v2.1: https://artificialanalysis.ai/agents/coding
  (mirror: https://benchlm.ai/benchmarks/aacodingagents)
- Terminal-Bench 4.1: https://benchlm.ai/benchmarks/terminalBench2 (snapshot 2026-11-17;
  the multi-model "Copilot Fusion" entry is excluded)
- SWE-bench Verified looked at, not used (no rows for current models, all self-reported,
  saturated): https://benchlm.ai/benchmarks/swe-bench-verified
- Prices and slugs: `GET https://openrouter.ai/api/v1/models` through `catalog.py`
  (278 models kept)

**Smoke tests (2026-11-19, owner-approved, on demand):** all 11 OpenRouter slugs passed. Each ran
one read-only task through `openrouter_run.py` (Codex, effort low): list `scripts/` with a shell
tool call and report the `.py` count. Every run exited 0 in 5-15 s and used 11k-56k tokens; none
dropped. Counts were not graded (fable and opus answered 13, sonnet 10, the rest 12 of 12): the
test checks tool calling, not care at low effort. Spend: $1.19 (owner-reported; the `/key` counter
lags), about 314k tokens. Owner: never smoke-test `fable` again; test only new or changed slugs.
Codex names `gpt-6.1-terra`, `gpt-6.2-sol` and `gpt-6.2-astra` are not yet in this
machine's Codex model cache; `engine_name` skips them until they appear.

## 2026-11-22: review, no change

Checked every catalog model added since 2026-10-25 against the map. None replaces a mapped model.

| model | AA Intelligence Index | ~composite | blended $/Mtok | verdict |
|---|---|---|---|---|
| Gemini 4 Neon | 61 | 94 (1 source) | 6.00 | not added: Gemini 4 Carbon (93) costs 4.00 and already covers Opus within 3 points |
| Qwen4 Max | 43 | 67 | 2.14 | not added: GPT-6.1 Terra (83) costs 2.00 |
| Hy4 | 35 | 54 | 0.63 | not added: below Haiku (58, 0.20) |
| Inkling 2 Small | 31 | 48 | 0.47 | not added: below Haiku |
| Inkling 2 Mini | 20 | 31 | 0.13 | not added: below GPT-6 Luna (36); JSON reliability for the decider unknown |
| GPT-6.2 Sol Pro, GPT-6.2 Astra Pro | – | – | 4.00, 16.00 | no published scores; same price as Sol and Astra, re-check when scored |
| Hy4 Flash, Nex N2.6, DaisyRose 27B | – | – | 0.06-0.58 | no published scores |

Mapped models' AA Intelligence scores are unchanged (Sonnet 5.5 now 55). Terminal-Bench 2.1 figures
from the two mirrors disagree widely (Hy4: 85.4 vs 55.1) and were not used. The AA Coding Agent
Index page could not be read (JS-rendered). Perplexity `sonar*` slugs are absent from `catalog.py`
output only because they list no tool calling; `research_run.py` calls them directly.

**Evidence** (retrieved 2026-11-22): https://artificialanalysis.ai/leaderboards/models;
https://benchlm.ai/benchmarks/terminalBench2 (snapshot 2026-11-20, not used); prices and slugs from
`GET https://openrouter.ai/api/v1/models` through `catalog.py` (278 models kept).

**Spend:** none (no smoke tests; nothing changed).

## 2026-12-19: swap gpt-6.2-astra for gpt-6.3-astra in the supercritical rows

Approved by the owner on 2026-12-19. Added `gpt-6.3-astra` (codex `gpt-6.3-astra`, openrouter
`openai/gpt-6.3-astra`, score 97). Replaced `gpt-6.2-astra` with it in `review.supercritical`,
`architecture.supercritical` and `research.supercritical`. The `gpt-6.2-astra` entry is kept.
Plugin version 0.26.1 to 0.26.2; `map_meta.reviewed` set to 2026-12-19.

Evidence (retrieved 2026-12-19): Terminal-Bench 4.1 67.3 vs 62.1 for 6.2, vendor-reported
(https://zapier.com/benchmarks/gpt6_3-astra-report); Sonar pass rate 85.29 vs 85.48 for 6.2
(https://www.sonarsource.com/blog/openai-gpt-6-3-astra-evaluation/). The score is held at 97, equal to 6.2,
until the Artificial Analysis composite is checked. The Codex name is not yet verified.
Catalog: `openai/gpt-6.3-astra` is listed at blended 16.0 $/Mtok. No smoke test: the openai provider
passed on 2026-11-19. Spend: none.

## 2026-12-19: free public-leaderboard check of the candidates

Method: `composite.md`. Evidence (read 2026-12-19, free): BenchLM Terminal-Bench table
(https://benchlm.ai/benchmarks/terminalBench2, snapshot 2026-12-19); Artificial Analysis FrontierCode 2.0
(https://artificialanalysis.ai/evaluations/frontiercode-2-0); Artificial Analysis leaderboard
(https://artificialanalysis.ai/leaderboards/models). The Artificial Analysis coding page did not expose
per-model values. Only comparable results were used: the Intelligence Index changed version, so it was not
used.

Composites on the comparable benchmarks:
- `gpt-6.3-astra`: Terminal-Bench 4.1 68.18 (BenchLM official) gives 103.7; FrontierCode 2.0 48.1 gives
  98.0; mean 100.8, composite 101 from 2 benchmarks.
- `gpt-6.2-astra` on the same two: 62.12 gives 94.5; 49.0 gives 99.8; composite 97. On comparable public
  results 6.3 is ahead of 6.2 by about 4 points.
- `kimi-k3`: Terminal-Bench 4.1 23.03 (1 benchmark, not scored).
- `qwen4-max`: Terminal-Bench 4.1 45.15 (1 benchmark, not scored).
- `deepseek-v4-pro`: Terminal-Bench 4.1 6.67 (1 benchmark, not scored).
- `kimi-k2.7-code`, `qwen4-35b-a3b`: no comparable Terminal-Bench 4.1 result; not scored.

Decisions:
- `gpt-6.3-astra` stays in the supercritical rows (the approved swap). The config score stays at 97: the
  computed 101 would rank it above `fable` in `review.supercritical` under the tie rule, which the owner's
  rule forbids (`composite.md` rule 8).
- Not added, and the earlier Kimi and Qwen trial proposals are withdrawn: `kimi-k3`, `kimi-k2.7-code`,
  `deepseek-v4-pro`, `qwen4-max`. Their official Terminal-Bench 4.1 results (23, 7 and 45) sit below the
  mapped mid-tier models (`gpt-6.1-terra` 53.3, `gemini-4-hydrogen` 56.4 on the seed reference). Vendor
  Terminal-Bench 2.1 figures of 85 to 88 use another benchmark version and were not used.
- `qwen4-35b-a3b`: not added. No comparable public result exists, and a trial needs one.
- Open item, not done here: the reference values need re-basing to the current benchmark versions. That
  changes every score, so it waits for the owner.

Spend: none.

## 2026-12-19: re-base on current public versions

Approved by the owner. Method: `composite.md`, now two benchmarks:
- Artificial Analysis Intelligence Index, reference 62 (Claude Fable 5.2, Max), https://artificialanalysis.ai/leaderboards/models.
  The leaderboard page names no version; the "v5.1" label comes from a related link on the FrontierCode page.
- Terminal-Bench 4.1 official table, reference 68.18 (GPT-6.3 Astra, Codex, max), https://benchlm.ai/benchmarks/terminalBench2
  (snapshot 2026-12-19). "Copilot Fusion" (71.21) is excluded.

Reduced from five benchmarks because the others could not be read for every model (see `composite.md`).

| model | Intelligence Index | Terminal-Bench 4.1 | score (was → now) |
|---|---|---|---|
| `fable` | 62 | 65.76 | 98 → 98 |
| `gpt-6.3-astra` | 61 | 68.18 | 97 → 99 |
| `opus` | 55 | 65.76 | 95 → 93 |
| `gemini-4-carbon` | 55 (High) | 64.55 | 93 → 92 |
| `sonnet` | 52 | 63.94 | 92 → 89 |
| `gpt-6.2-sol` | 54 | 61.52 | 90 → 89 |
| `gemini-4-hydrogen` | 50 | 56.36 | 84 → 82 |
| `gpt-6.1-terra` | 47 | 53.33 | 83 → 77 |
| `haiku` | 34 | 40.00 | 58 → 57 |
| `gpt-6-luna` | 24 | 15.15 | 36 → 30 |
| `gpt-6.2-astra` | not on page | 62.12 | 97 held (one benchmark; computed 91) |
| `deepseek-v4.1-flash` (1017) | no matching snapshot (1214 shows 38) | 38.48 | 56 held (one benchmark; computed 56) |

The research-only Perplexity slugs are not scored; their placeholders are unchanged.

Consequences and decisions:
- Sonnet (89) is now 4 points below Opus (93), outside the 3-point coverage tolerance. The tolerance was not
  loosened. Opus on Claude alone at complex and critical is an accepted human-review gap, added to
  `tests/test_route_engine.py`. The owner can revisit the tolerance.
- `gpt-6.3-astra` (99) is above `fable` (98), but the supercritical review row keeps Fable first (owner rule).
- Plugin version 0.26.2 to 0.26.3. The routing tests pass (104). The full suite was rerun after this change.

Spend: none.

## 2026-12-19: review tolerance 3 to 4 points

Owner decision: reviews for Opus on Claude alone at complex and critical are automatic again. The
coverage tolerance `SIMILAR_POINTS` in `scripts/route_engine.py` goes from 3 to 4 points. Reason: after the
re-base, Sonnet (89) is 4 points below Opus (93). The two accepted gaps added on 2026-12-19 are removed from
`tests/test_route_engine.py`; the Opus gap at supercritical stays, since Fable is the supercritical reviewer.
Docs that named the tolerance were updated (`README.md`, `docs/AI_CONTEXT.md`,
`skills/cost-aware-orchestration/references/routing-policy.md`, `.agents/skills/review-models/SKILL.md`).
Plugin version 0.26.3 to 0.26.4. The routing and model-map tests pass (104). Spend: none.

## 2026-12-19: cheap tier review and smoke test of mistralai/mistral-5-flash

Owner asked whether the cheap rows (trivial, scout, style_review, docs, decider) moved with the prices and
scores found. They did not: the two-benchmark rule in `composite.md` keeps single-benchmark models out of
rows. The cheap candidates found on the public list (blended $/Mtok; Artificial Analysis Intelligence
Index v5.1 when listed):
- `mistralai/mistral-5-flash`: 0.123; index 37 (haiku is 34 at 0.20). One benchmark, not scored.
- `mistralai/mistral-5-nano`: 0.0615; index 33. One benchmark, not scored.
- `qwen/qwen4-35b-a3b`: 0.0525; index 24. One benchmark, not scored.
- `deepseek/deepseek-v4.1-flash-1214`: index 38, Terminal-Bench 4.1 56.97, but 0.262 (the mapped slug is
  `-1017` at 0.175, Terminal-Bench 4.1 38.48).

Smoke test (owner-approved, 2026-12-19): `mistralai/mistral-5-flash`, read-only, one tool-calling task
(count `.py` files in `scripts/`). It made the tool call and reported 20, which matches the directory.
Spend: about 11k tokens, under one cent (OpenRouter list prices: $0.084/Mtok input, $0.24/Mtok output).
This is the first Mistral provider check; the provider is now usable for later cheap-tier decisions.

Decision: no row change. Mistral 5 Flash has one comparable public result, so under `composite.md` it
cannot be scored or placed. Recommendation for the owner: accept one comparable benchmark for the cheap roles
only (trivial, scout, style_review, docs), where a wrong pick is caught by tests and review is not run.
That would put `mistralai/mistral-5-flash` ahead of DeepSeek V4.1 Flash (0.175) and Haiku (0.20) there.

Owner approved the cheap-role exception on 2026-12-19 (`composite.md` rule 9). Applied: `mistral-5-flash`
added (openrouter `mistralai/mistral-5-flash`, score 60 = 37 / 62 on the Intelligence Index, one benchmark).
It is first in `implementation.trivial`, and in `scout`, `style_review` and `docs` for every route. The
order stays cheapest first (0.123, then DeepSeek 0.175, then Haiku and Luna 0.20). The decider row is
unchanged: its JSON reliability is not tested. Not added: `mistral-5-nano` (0.0615, index 33) and
`qwen4-35b-a3b` (0.0525, index 24). Both need their own smoke test first (a new cheapest slug of the Mistral
provider, and a new Qwen provider), and their index scores are below Haiku's, so the owner should decide that
separately. Plugin version 0.26.4 to 0.26.5. Routing and model-map tests pass (104). Spend: the 2026-12-19
Mistral smoke test only.

## 2026-12-19: Mistral 5 Nano in the cheap rows, decider JSON tests, decisions-model plumbing

- Nano smoke test (owner-approved, cap 5 cents): `mistralai/mistral-5-nano`, read-only, one tool call that
  counts the `.py` files in `scripts/`. It reported 20, which matches the directory. Spend: 12,456 tokens at
  $0.042 in / $0.12 out per Mtok, under 0.1 cent.
- Placed `mistral-5-nano` first in `implementation.trivial` and in `scout` for every route. Score 53 =
  33 / 62 on the Intelligence Index (one benchmark; the cheap-role exception in `composite.md` rule 9).
  Cheapest first ($0.0615 blended). Plugin 0.26.6.
- Decider JSON test (owner-approved, 5-cent cap per run; the 20 labelled prompts are in the scratchpad, not
  the repo). Route = the decider's own rubric. "Critical lower" counts critical prompts answered with a
  lower route (the dangerous direction). Supercritical prompts are excluded from the comparison because the
  decider caps them at critical by design.

  | Model | Parsed | Exact (of 20) | Critical sent lower | Spend |
  |---|---|---|---|---|
  | Jev (decisions endpoint, `~typesafe/jev-latest`) | 20 | 18 | 0 | $0.00022 |
  | Haiku 5.5 | 20 | 18 | 0 | $0.0023 |
  | DeepSeek V4.1 Flash 1017 (current row) | 20 | 18 | 0 | $0.0020 |
  | GLM-5.3 Flash | 20 | 19 | 0 | $0.0009 |
  | Inkling 2 Mini | 20 | 18 | 0 | $0.0014 |
  | Mistral 5 Flash | 20 | 17 | 0 | $0.0014 |
  | Ling 3.0 Flash | 20 | 18 | 0 | $0.0005 |
  | HY4 Flash | 18 | 17 | 0 | $0.0013 |
  | Mistral 5 Nano | 20 | 16 | 0 | $0.0008 |
  | Qwen4 35B A3B | 20 | 16 | 1 (to trivial) | $0.0012 |
  | Ling 3.1 Flash | 20 | 18 | 1 (to trivial) | $0.0024 |
  | DeepSeek V4 Flash | 20 | 16 | 1 (to complex) | $0.0017 |
  | GPT-5 nano | 20 | 14 | 3 | $0.0021 |
  | Qwen 3.7 Flash | 4 | 4 | not comparable | $0.0025 |

  Qwen 3.7 Flash is out: 16 of 20 answers were not JSON. Jev also got the supercritical prompts as
  complex or critical, which the cap maps to critical anyway.
- Jev on `/chat/completions` returns HTTP 400: the model is a decisions model. Plumbing added (plugin
  0.26.7): `models.<id>.api` is `chat` (default) or `decisions`. A decisions model is asked the typed route
  (choice) and needs-research (noul) questions on `/api/v1/decisions`, and it may be listed only in
  `routing.decider`. Its answer fills the same fields as a chat answer.
- Index check: Artificial Analysis Decision Index v2.1 (decision models: tool calling, document extraction,
  decision invariance). Only Jev's value (66, median 69) is in the page text; the other candidates' values
  are in charts and could not be read. It cannot rank the candidates yet.
- Decider row: unchanged. Two open choices for the owner: (1) put Jev first (cheapest per call, top on our
  labelled set, alias not pinned); (2) GLM-5.3 Flash as the cheap chat option (17 of 18 non-supercritical,
  one standard prompt sent to trivial). Both fail the two-benchmark rule for the decider as written.

## 2026-12-19: decider row set to Jev, then GLM-5.3 Flash (owner approved)

- Owner approved (2026-12-19) `decider.standard` = `jev` (decisions model) then `glm-5.3-flash`, and the
  one-benchmark exception for the decider row, added to `composite.md` rule 9 with the test bar: at least
  19 of 20 parsed answers and no critical prompt answered lower.
- `jev`: `api: "decisions"`, openrouter `~typesafe/jev-latest` (the alias is not pinned: its behaviour can
  change without notice). Score 96 = AA Decision Index 66 / its median 69, not comparable with the
  Intelligence Index scores. Passed the test: 20 of 20 typed answers, 18 of 18 non-supercritical, no
  critical prompt answered lower, spend $0.00022.
- `glm-5.3-flash`: openrouter `z-ai/glm-5.3-flash`, score 42 = Intelligence Index 26 / 62. Passed the test:
  20 of 20 parsed, 17 of 18 non-supercritical, no critical prompt answered lower, one standard prompt sent
  to trivial. Spend about $0.0009.
- Haiku and DeepSeek V4.1 Flash 1017 leave the decider row; they remain in the other rows.
- Plugin 0.26.8.

- Review of the decisions path (2026-12-19): the `noul` question type is accepted by the live API (the Jev
  run above used it and all 20 answers parsed). The decisions path now also asks for the task type, so
  per-type rows apply, and a boolean research value is no longer read as a flag. Known limit: if the Jev call
  fails, the decider exits 3 and the session model classifies; GLM is not tried. A retry on the next model
  of the row would need model-level exclusion in the router and is not built yet.

## 2026-12-22: Claude Opus 5.6 and Sonnet 5.6 replace 5.5 on OpenRouter (owner approved)

- Owner decision: `anthropic/claude-opus-5.6` and `anthropic/claude-sonnet-5.6` replace the 5.5 slugs wherever
  they are used. Scores are held until each model has a second comparable benchmark (see below). The Claude engine
  (`opus`, `sonnet` aliases) already follows the newest release and is unchanged.
- Catalog check (`catalog.py`, free): both slugs list tool calling, 1M context, blended $8.00 (Opus) and
  $4.00 (Sonnet) per Mtok, the same prices as the 5.5 slugs. No paid smoke test: the `anthropic` provider
  has passed earlier.
- Evidence read on 2026-12-22:
  - Artificial Analysis leaderboard (https://artificialanalysis.ai/leaderboards/models): Claude Opus 5.6 Max,
    Default Fallback = 65; Claude Sonnet 5.6 Max, Default Fallback = 59; Claude Fable 5.2 Max, Default Fallback
    = 62 (the reference). The page shows no index version, but the reference row is on the same page.
  - Terminal-Bench (https://benchlm.ai/benchmarks/terminalBench2, table dated 2026-12-21): Opus 5.6 = 73.0% and
    Sonnet 5.6 = 67.9%, listed only under "Results reported by model developers" (Anthropic system card). Not on
    any official board, so not used.
- Composite (`composite.md`): each model has one usable benchmark, so neither is scored (rule 5). The cheap-role
  exception (rule 9) does not apply to these roles. Holds: `opus` 93 and `sonnet` 89 stay. Single values
  recorded for later: Opus 5.6 = 65 / 62 = 104.8 (105); Sonnet 5.6 = 59 / 62 = 95.2 (95).
- Rows unchanged: model ids and routing order are the same. Edits: `models.opus.engines.openrouter`,
  `models.sonnet.engines.openrouter`, `map_meta.reviewed` (2026-12-22), `tests/test_route_engine.py` (two
  OpenRouter-offer assertions), plugin 0.27.3 to 0.27.4.
- Not changed: the 5.5 mentions in the 2026-11 to 2026-12-19 log entries and in `.superpowers/` and `.claude/orchestrator/`
  (history).
- Spend: none.

## 2026-12-22: medium cap on supercritical research, Jev reachable again

- `research.supercritical`: `model_effort` holds `gpt-6.3-astra` at `medium` (owner rule: top models never run
  higher unless the user names it). `opus` and `sonar-deep-research` stay at the row's `high`.
- `jev` was never picked: OpenRouter's plain `/models` lists only text models, so the cached list lacked
  `~typesafe/jev-latest` and the router fell to `glm-5.3-flash`. `openrouter_budget.fetch_models` now asks for
  `output_modalities=text,decisions`; every mapped slug is in that list (checked 2026-12-22).
- Model ids and routing order unchanged. Plugin 0.27.4 to 0.27.5. Spend: none.

## 2026-12-24: Claude 5.6 scores, Sonnet writes and Opus reviews, Opus first at supercritical

Method: `composite.md` (references 62 and 68.18 unchanged). Both 5.6 models now have a second independent result, so the
holds of 2026-12-22 end. Evidence read 2026-12-24:
- Artificial Analysis Intelligence Index, https://artificialanalysis.ai/leaderboards/models.
- Terminal-Bench 4.1 official table, https://benchlm.ai/benchmarks/terminalBench2.

| model | Intelligence Index | Terminal-Bench 4.1 | percentages | score (was → now) |
|---|---|---|---|---|
| `opus` (5.6) | 65 | 70.30 | 104.8, 103.1 | 93 → 104 |
| `sonnet` (5.6) | 59 | 69.39 | 95.2, 101.8 | 89 → 98 |

No other score changes. Index and cost per task by effort (same Artificial Analysis page; API prices, so subscription
quota may drain differently):

| Model / effort | Index | Cost per task |
|---|---|---|
| Opus 5.6 max / xhigh | 65.2 / 62.1 | $11.54 / $3.48 |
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

Row changes ("owner" = approved by the owner on 2026-12-24; "builder" = the builder's choice):

| Row | Now | Reason | By |
|---|---|---|---|
| implementation.critical | sonnet | Opus (104) stays free to review Sonnet (98): the reviewer is the stronger model | owner |
| implementation.complex | sonnet, gpt-6.2-sol | the same split, so Opus leaves the row; Carbon costs about six times Sonnet for one index point | builder |
| implementation.standard | sonnet, gpt-6.2-sol | Terra and Hydrogen at medium score far below Sonnet and Sol; Carbon costs ten times Sonnet | builder |
| review.standard | gpt-6.1-terra, sonnet, gpt-6.2-sol, opus | Carbon leaves on cost; Terra stays as the first pass on Sol's work with Codex alone | builder |
| review.complex, review.critical | sonnet, gpt-6.2-sol, opus | Carbon leaves on cost; Opus reviews Sonnet | builder (Opus reviewing critical: owner) |
| review.supercritical, architecture.supercritical | opus (`xhigh`), fable, gpt-6.3-astra (`medium`) | Opus scores highest and runs on the subscription; at `high` the tier would match critical | owner |
| implementation.trivial; scout, style_review, docs (all routes) | `gpt-6.1-terra` inserted before `gpt-6-luna` | exception to cheapest-first: Luna at low is not sufficient (8.9); it stays last for accounts without Terra | builder |

Owner approvals (2026-12-24):
- Sonnet writes critical work and Opus reviews it.
- Opus first for supercritical planning and review, at `xhigh`. This replaces "Fable first" (`composite.md` rule 8). Fable
  and Astra still appear only in supercritical rows, run at `medium` unless the user names an effort, and never implement.
- Supercritical starts automatically.
- Codex alone, standard work: Sol writes, Terra reviews and a human checks.

Builder's choices beyond the rows:
- The decider's `supercritical` answer stands at or above the existing `decider.min_confidence` (0.9); below it the task
  runs as critical. No keyword trigger.
- A critical task still red after its fix passes is rerun once as supercritical, then the owner is asked.
- The Gemini `models` entries stay, so project configs that name them keep working.

Consequences: the accepted gap for Opus on Claude alone at supercritical is gone, because Opus no longer writes there. The
review tolerance stays at 4 points. Sonnet is 6 points below Opus, so when Opus writes code (a failed fix, or a project that
pins it) a human checks the review. Fable (98) and Astra (99) are also outside the tolerance.

Plugin 0.31.0 to 0.32.0. No smoke tests: no new slugs. Spend: none.

## 2027-01-01: Grok 5 check, Muse Ember 1.1 added, cheap rows back in price order (owner approved)

Method: `composite.md` (references 62 and 68.18 unchanged). Evidence read 2027-01-01:
- Artificial Analysis Intelligence Index, https://artificialanalysis.ai/leaderboards/models and
  https://artificialanalysis.ai/models/grok-5.
- Terminal-Bench 4.1 official table, https://benchlm.ai/benchmarks/terminalBench2 (snapshot 2027-01-01).
- Prices: `catalog.py` (OpenRouter list prices, blended $/Mtok).

Grok 5: not added. It is in beta and OpenRouter lists no slug for it (`~x-ai/grok-latest` still has Grok 4.7's context and
price). One usable benchmark: index 60 (Max and High), single value 96.8 (97); Medium 57, Low 48. It has no row in the
official Terminal-Bench table; the published 67.7 equals the vendor's launch figure and was not used. At high effort it
costs $2.98 per task, against $2.20 for Opus 5.6 (index 61.2) and $1.43 for Sonnet 5.6 (54.2), both read 2026-12-24. The $2.98
is from the leaderboard. Its list price ($2 in, $6 out, blended 3.00) is below Sonnet's, so weigh cost per task, not
only blended price, before placing it. Recheck when it has a slug and an official Terminal-Bench result.

| model | Intelligence Index | Terminal-Bench 4.1 | blended price (was, now) | score (was, now) |
|---|---|---|---|---|
| `deepseek-v4.1-flash` (1017) | no matching snapshot | 38.48 | 0.175, 0.105 | 56 held |
| `mistral-5-nano` | 34 | not on the official table | 0.0615, 0.123 | 53, 55 (one benchmark) |
| `muse-ember-1.1` | 37 | 47.27 | new, 0.14 | new, 65 |
| `haiku` | 34 | 40.00 | 0.20, 0.20 | 57, 57 |
| `mistral-5-flash` | 37 | not on the official table | 0.123, 0.246 | 60, 60 (one benchmark) |
| `glm-5.3-flash` | 26 | 36.97 | not compared, 0.119 | 42, 48 (now two benchmarks) |

Rows, cheapest first again (Terra before Luna stays):
- `implementation.trivial` and `scout`: deepseek-v4.1-flash, mistral-5-nano, muse-ember-1.1, haiku, mistral-5-flash,
  gpt-6.1-terra, gpt-6-luna.
- `style_review` and `docs`: the same without mistral-5-nano, which was placed only in the trivial and scout rows on
  2026-12-19; this review does not widen that.
- No other row changes. Every other recomputed score matches the config.

Considered and not added: Gemini Helium (55 and 60.61, composite 89): it ties `gpt-6.2-sol` but costs $3.78 per task
at xhigh, against $1.14 for Sol at max (the leaderboard rows, read 2027-01-01).

Smoke test (owner-approved): `meta/muse-ember-1.1`, read-only, one task that counts the `.py` files in `scripts/`. It made
the tool call and reported 22, which matches the directory. The `meta` provider has now passed. Spend: 39,102 tokens, at most
1.4 cents even if every token were output, at list prices ($0.07 in, $0.35 out per Mtok).

Plugin 0.32.2 to 0.32.3.
