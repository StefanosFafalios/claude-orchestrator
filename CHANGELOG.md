# Changelog

## 0.26.9 - 2026-12-19

### Added
- When the Jev (decisions model) answer is unusable, or its endpoint answers HTTP 400 or 404, the decider's
  fallback message asks the owner to open a GitHub
  issue on the plugin's repository for the fix.

## 0.26.8 - 2026-12-19

### Added
- The decider runs OpenRouter decisions models (`/api/v1/decisions`) as well as chat models. A model sets
  `"api": "decisions"`, and only `routing.decider` may list it.
- The decider row is `jev`, then `glm-5.3-flash`. The decider accepts a one-benchmark model after a labelled
  route test.
- `mistral-5-nano` joins the cheap rows; `mistral-5-flash` joins the trivial implementation row.

### Changed
- Composite scores are re-based, and review tolerance is 4 points.
- The decisions request asks for the task type. A boolean research answer no longer counts as a research flag.

## 0.26.1 - 2026-12-13

### Fixed
- Codex usage is read from the newest session log that has rate-limit windows. A newer session that
  logs empty `rate_limits` no longer hides the last real reading, so a Codex engine whose window has
  reset returns to `healthy`.

## 0.26.0 - 2026-12-12

### Added
- OpenRouter account credits. Set `openrouter.management_key_file` (or `OPENROUTER_MANAGEMENT_KEY_FILE`)
  to a read-only management key file. `verify` and `refresh` cache `GET /credits`; routing treats credits
  below `openrouter.budget.per_run_usd` as `limited` and below `thresholds.openrouter_low_credits_usd`
  (default 5) as `near_limit`. `engine_state.py status` prints the credits left.
- `/cost-aware-orchestrator:setup` asks, as an optional step, for the management key file.
