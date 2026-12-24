# Composite score

The `score` (0-100) of every model in `templates/orchestrator.config.json` is computed this way. Use
this method only; change it by editing this file and logging the change in `decision-log.md`.

## Inputs

Two public benchmark results, both from published leaderboards that were readable on the re-base date:

| Benchmark | Source | Reference (best single-model result, = 100) |
|---|---|---|
| Artificial Analysis Intelligence Index, v5.1 | https://artificialanalysis.ai/leaderboards/models | 62 (Claude Fable 5.2, Max) |
| Terminal-Bench 4.1, official table | https://benchlm.ai/benchmarks/terminalBench2 | 68.18 (GPT-6.3 Astra, Codex, max reasoning) |

Each input is a published result with its source URL and retrieval date. Vendor launch numbers are not
inputs. Multi-model entries are excluded ("Copilot Fusion" at 71.21 on Terminal-Bench 4.1).

The reference values are fixed until the next owner-approved re-base. The benchmark set was reduced to these
two on 2026-12-19 because the other benchmarks could not be read for all models: the Artificial Analysis
Coding Agent Index v2.1 page exposes no per-model values, FrontierCode 2.0 shows three scores on the readable
page, and the Terminal-Bench 4.0 table is no longer shown on the Artificial Analysis page. The seed set
(2026-11-18) is in `decision-log.md`.

## Procedure

1. Take each model at its best published configuration (usually max effort, as the source labels it). Use
   the number that the source reports for that configuration.
2. For each benchmark the model has a result on, compute `result / reference * 100`.
3. Composite = the mean of those percentages, rounded to the nearest integer.
4. A benchmark with no published result for the model is left out of the mean. It is not counted as 0.
5. A model with results on fewer than two benchmarks is not scored. It keeps its current config score
   (a hold), and the decision log records the single computed value and the reason. It is not added to a
   routing row unless its existing score is held and the owner approves.
6. A result shown as an estimate, or from a different index version than the reference, is not used. A
   model must be matched to the snapshot of its result (for example "DeepSeek V4.1 Flash 1017" and "1214"
   are different snapshots; use the one that matches the catalog slug).
7. A composite above 100 is possible when a model beats the reference. The reference is not moved to fit
   it.
8. A higher composite must not reorder a row where the owner set an order. The supercritical review
   and architecture rows keep Opus first, then Fable, then Astra (owner rule), whatever the scores say. Other rows keep
   the cheapest-first order with ties broken by score, except Terra before Luna (`SKILL.md`, Fit).
9. Cheap-role exception (owner decision, 2026-12-19): for the trivial implementation, scout, style_review and
   docs rows, a model with one comparable benchmark may be placed. Its score is that benchmark alone, by the
   same formula (`result / reference * 100`), and the log says "one benchmark". Such scores are not comparable
   with two-benchmark scores, so these rows keep the order of rule 8 and use score only to break price
   ties. The decider row may place a model with one comparable benchmark only after it passes the labelled decider
   test (owner decision, 2026-12-19): at least 19 of 20 parsed answers and no critical prompt answered with a
   lower route. The log records the test. A decisions model (`api: decisions`) is scored from its own index
   against that index's median (value / median * 100); its score is not comparable with the Intelligence Index.

## Recording

In the decision-log entry, record for each model: the composite, the number of benchmarks used, each raw
result with its source and date, and any hold. Keep the `score` in the config equal to the logged composite
except for holds.

## Worked check

Claude Opus 5.6 on 2026-12-24: Intelligence Index 65 (Max) and Terminal-Bench 4.1 70.30.
Percentages 104.8 and 103.1. Mean 104.0, rounded to 104, which matches the config.

## Changing the reference values

A re-base (new reference values, new benchmark set, or new scores for every model) is a decision for the
owner, logged in `decision-log.md` with the reason and the previous values.
