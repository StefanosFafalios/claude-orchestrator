# Changelog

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
