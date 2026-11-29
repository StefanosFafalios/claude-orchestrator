# Subscription-first routing (part 1 of 3)

## Intent

The owner pays for Claude and Codex subscriptions up front; OpenRouter bills per token.
Today a routing row is ordered cheapest-first by OpenRouter price, so with OpenRouter healthy
it wins many rows (DeepSeek for scout/style/docs/trivial/decider, Gemini Carbon for complex
implementation and reviews). Owner, 2026-11-28: prioritize subscription models; "when
subscriptions are near 5% start asking for going via the openrouter route. never use it
without asking". Supersedes the OpenRouter part of the adaptive split in
`2026-11-18-openrouter-engine-design.md`.

## Goals

- Pick from healthy or near-limit Claude/Codex first, in the order the row lists the models.
  Rows, score bars and the reviewer rule stay the same.
- OpenRouter is never used without the owner's yes, for every use: implementation, review,
  research, decider.
- The router offers OpenRouter only when:
  - no subscription engine serves a row model (Fable), or
  - every subscription engine that serves one has at most `thresholds.openrouter_ask_pct`
    (default 5) percent remaining, or is limited, unavailable or excluded.

## Non-goals and anti-goals

- No change to the rows, model scores or effort levels.
- Failure if: OpenRouter spends money without a yes, or a headless run hangs waiting for one.

## Approaches

1. **Router decides, session asks (chosen).** `route_engine` never returns
   `engine: openrouter` on its own. It returns:
   - the best subscription route,
   - `openrouter_offer: {model, reason}` when the conditions above hold.

   The session asks the owner, then reruns the route with `--allow-openrouter`.
   - Upside: one place in the code enforces the rule.
   - Downside: one extra route call after a yes.
2. Keep the router as is, and let the hook text tell the session to ask before any
   OpenRouter run. Rejected: an instruction to the session can be skipped, and the router
   would still pick DeepSeek over Haiku.
3. Remove OpenRouter from the config defaults. Rejected: it loses Fable and the
   when-quota-runs-out option.

## Design

- **`route_engine._select`**
  - Without `allow_openrouter`, OpenRouter is not a candidate.
  - When it is not a candidate, an `openrouter_offer` is attached if:
    - it serves a row model, and
    - no subscription engine serves a row model with more than `openrouter_ask_pct`
      remaining.
  - The adaptive split now balances only Claude and Codex. Its OpenRouter branch is deleted.
- **With `--allow-openrouter`**
  - OpenRouter is a candidate only for models no healthy, non-excluded subscription engine
    serves above the ask line. The other models behave as before.
  - `--allow-openrouter` never overrides the budget pause (exit 43) or the spend caps.
- **When no subscription route is left**
  - The result is `engine: none` with the offer attached.
  - Headless (`--headless`): no offer, and the existing "requires human" path applies.
- **Config:** add `thresholds.openrouter_ask_pct: 5` to the template and the validation.
  `thresholds.critical_limit_pct` is read nowhere; this change leaves it alone.
- **Approval scope (my call):** a yes covers one task id, so the rest of that task (review,
  rerun after a limit) does not ask again. It is stored with
  `engine_state.py approve-openrouter --task-id <id>`. Cost if wrong: the owner wanted a
  yes per call, which is one more question per step.
- **Hook and skill text:**
  - When a route carries `openrouter_offer`, call AskUserQuestion with these options:
    - OpenRouter model (pay per use)
    - the near-limit subscription route, when there is one
    - stop
  - The per-tier lines then show subscription models, for example `scout=haiku`, not
    DeepSeek.
- **Decider** (`decide_route.py`, one OpenRouter call per prompt): stays on. The owner's
  standing yes (2026-11-28: "keep it on") covers it, so it routes with
  `allow_openrouter=True`.
- **Research:** the researcher agent on Claude runs first. Paid Perplexity search only on a
  yes.
- **Tests:**
  - DeepSeek row → Haiku on Claude
  - Carbon review row → Sonnet or Opus
  - Fable row → no engine plus an offer
  - Claude at 4% with Codex limited → offer
  - Claude at 6% → Claude, no offer
  - headless → no offer
  - with `--allow-openrouter` and approval → OpenRouter
  - adaptive split never picks OpenRouter
  - the decider still runs on OpenRouter without a per-task approval

## Left to the builder

- The exact JSON field names beyond `openrouter_offer`.
- Wording of the hook line.
- Nothing on the decider: its row stays as it is.
