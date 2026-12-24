---
name: review-models
description: Use when reviewing which OpenRouter/Claude/Codex models the plugin should route to, or when new models are released.
---

# Review models

Maintainer-only (lives in this repo's `.agents/skills/`, linked from `.claude/skills/`, not shipped). Updates the capability
map in `templates/orchestrator.config.json`:

- `models`: canonical model id -> `{score, engines: {claude|codex|openrouter: name}}`
- `routing`: role (`scout`, `architecture`, `implementation`, `review`, `style_review`, `docs`, `decider`, `research`) ->
  route (`trivial`, `standard`, `complex`, `critical`, `supercritical`) ->
  `{models: [ranked ids], effort}`. Top models (`fable`, `gpt-6.3-astra`) run at `"medium"` (owner rule: never higher unless the user names it). `implementation.supercritical`
  reuses the critical row: top models never implement.

Never update the map unattended; every change passes owner approval (step 4).

## 1. Catalog

```bash
python3 .agents/skills/review-models/catalog.py > /tmp/catalog.json   # or --input saved.json
```

Fetches the public `/models` list (`OPENROUTER_API_BASE` overrides the host) and keeps models
with tool calling, context >= 64k (`--min-context`), not `:free`/`:batch`/`~alias`, priced, and
not expired. Output is cheapest-first with `blended_usd_per_mtok = (3*prompt + completion)/4`.

## 2. Evidence

- Coding/agentic benchmarks only. `composite.md` names the ones the score uses.
- Record every score with its source URL and date.
- OpenRouter usage rankings are popularity, not quality evidence. Ignore them.
- Fold the scores into one composite `score` 0-100 and write it to `models.<id>.score`. The method is
  fixed in `composite.md` (next to this file); follow it exactly and log any change there.

## 3. Fit

- Set a minimum score bar per role x route.
- Add type rows only with per-type benchmark evidence, ordered cheapest-sufficient first
  and subject to the same reviewer coverage rule as tier rows; no evidence, no row.
- List every model clearing the bar. Order every row cheapest-first by blended OpenRouter
  price; on a tie, the higher score goes first. Review rows can stay cheapest-first because
  the router keeps quality: it takes the first reviewer that scores at least the
  implementer's model and is not that model. Two exceptions: the supercritical rows (below), and
  `gpt-6.1-terra` before the cheaper `gpt-6-luna` in the trivial, `scout`, `style_review` and `docs` rows, because
  Luna at `low` is not sufficient (index 8.9). Luna stays last for Codex accounts without Terra.
- Set a row's `model_effort` only from benchmark results measured at different effort
  levels: a model's override is the cheapest effort whose score still meets the row's bar,
  so a stronger model may get a lower effort and a weaker fallback a higher one. No
  evidence, no new override, except to hold a top model at `medium` in a higher-effort row (owner rule).
  `opus` runs at `xhigh` in the supercritical `review` and `architecture` rows (owner rule): at `high` they would match
  the critical rows. The per-effort table in `decision-log.md` (2026-12-24) has the scores and costs.
- Coverage: for every model an implementation row can pick on a Claude-only or a
  Codex-only setup, the review row for that route must hold a different model on the same
  engine scoring at least as high, or within 4 points when the row holds nothing stronger
  (the shipped-template test in `tests/test_route_engine.py` checks this). Strong models
  appended at the end of a review row cost nothing until needed. Never add a top model to
  get coverage. Accepted gap (human review): GPT-6.2-sol on Codex alone below critical;
  the test lists it, so a new gap must be added there on purpose.
- Never add a model below the quality bar just to give an engine work (no Codex-only tails):
  unavailable Codex names are skipped automatically.
- The supercritical `review` and `architecture` rows hold `opus`, then `fable`, then `gpt-6.3-astra` (owner rule).
  The top models (`fable`, `gpt-6.3-astra`) are fallbacks there and appear only in supercritical
  rows (owner rule; Fable runs only on OpenRouter): their effort is `medium` unless the user explicitly names an override.
- `docs` (the end-of-task doc updater) follows the `style_review` rule: the same models and
  effort, cheapest-first, `low`. A config without `routing.docs` routes on `style_review`.
- `decider` (the cheap tier classifier) has a single `standard` row: the cheapest models
  that reliably return tool-free JSON, score bar about the trivial implementation bar,
  cheapest-first, effort `low`. Only its OpenRouter names are used; a model with `"api": "decisions"`
  may be listed only here; a config without `routing.decider` has no decider.
- `research` rows come from search/research benchmarks, not coding scores: subscription models
  first, then OpenRouter-only search models (`sonar`, `sonar-reasoning-pro`, `sonar-deep-research`),
  never `fable`. Their `score` values are placeholders: keep them out of review and implementation rows.
  A config without `routing.research` never researches.
- Trivial tasks get no scout and no model review: there are no `review`, `style_review`,
  `scout` or `docs` rows for `trivial` (`model_map.UNUSED`).
- The same canonical model on several engines is one `models` entry with several `engines`
  names (e.g. `claude` and `openrouter` slugs).
- Claude aliases (`haiku`, `sonnet`, `opus`) move with each Claude release while OpenRouter
  slugs are pinned: re-run this review on every Claude release.

## 4. Proposal

Present a table: role, route, current, proposed, score, blended price, reason. Stop and wait
for the owner's approval before touching any file.

## 5. Apply

1. Edit `templates/orchestrator.config.json`, including `map_meta.reviewed` (today's date).
2. Bump `version` in `.claude-plugin/plugin.json`. (A seed done in the same release as another
   bump does not bump twice.)
3. Check every OpenRouter slug for free: it must appear in `catalog.py` output (the slug
   exists and lists `tools`); drop or fix any that does not. No model call, no spend.
   Exempt, because `catalog.py` filters them out by design: `sonar*` (no tool calling;
   `research_run.py` calls them directly) and `"api": "decisions"` models (the Jev `~` alias).
4. Paid smoke test, only when needed: a slug from a provider no mapped model has passed yet,
   or a slug that failed in real use. Run the cheapest such slug of that provider (a pass
   covers the provider's path for its pricier models):
   `OPENROUTER_MODEL=<slug> OPENROUTER_SANDBOX=read-only python3 scripts/openrouter_run.py <task-file>`,
   where the task file asks the model to list one file. Never `fable` (the top-priced model).
   Plugin plumbing tests never need a mapped model: use a `:free` slug or the cheapest one,
   with a throwaway task (free providers may log prompts; never send project code).
   This spends real money with the owner's key: get explicit owner approval first, and never
   print or store the key. Drop models that fail tool calls. `decision-log.md` records which
   providers have passed and what each run cost.
5. Append a dated entry to `.agents/skills/review-models/decision-log.md`: what changed,
   evidence links, and the spend of the smoke tests.
6. Run `python3 -m pytest -q && ruff check .`.
