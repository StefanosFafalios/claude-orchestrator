# Changelog

## 0.32.6 - 2027-01-01

### Changed
- The injected policy says that routing rows outrank an agent's general defaults about delegating. This covers routing
  only, never approvals, permissions or safety, and your own instructions still win.
- Each step's line names its role and engine. Work at standard tier or above that the session does itself, where the row
  names an agent or engine, must say `inline: <role>, <reason>` instead of passing silently. Reviewing
  its own code inline is never allowed.

## 0.32.5 - 2027-01-01

### Fixed
- A research step that takes over from a handoff now gets the `--query` question. Codex keeps web search on, and
  OpenRouter receives only the query, never the handoff text.

## 0.32.4 - 2027-01-01

### Fixed
- A research step that runs on a Claude agent now gets the `--query` question; it was dropped, leaving an empty brief
  when there was no `--brief`. A research step with neither now exits with an error.

## 0.32.3 - 2027-01-01

### Changed
- The cheap rows (trivial implementation, scout, style review, docs) are back in price order on OpenRouter: DeepSeek V4.1
  Flash first, Mistral 5 Flash after Haiku. Muse Ember 1.1 (`meta/muse-ember-1.1`) joins them, ahead of Haiku.

## 0.32.2 - 2026-12-24

### Changed
- A decider confidence outside 0..1 counts as the nearest valid value again: 1.2 is full confidence, -0.2 is none.
  0.32.1 counted every such value as none.

## 0.32.1 - 2026-12-24

### Fixed
- A decider confidence outside 0..1 counts as 0.0 instead of full confidence, so it no longer starts supercritical work
  or skips the question to you.
- A resumed split `/smart-task` run that stops again now lists the earlier runs' models in `writers` too.

## 0.32.0 - 2026-12-24

### Changed
- Routing follows the measured Claude 5.6 scores (`opus` 104, `sonnet` 98): Sonnet writes standard, complex and critical
  work, and Opus plans complex and critical work and reviews all three. While Claude is out, OpenRouter offers Sonnet for critical work.
- Supercritical planning and review run on Opus at `xhigh`, on the Claude subscription, so a Claude-only setup no longer
  waits for a human review, except when Opus wrote code in a failed critical run. Fable and GPT-6.3-astra, at `medium`, are the fallbacks.
- Supercritical starts automatically: the decider's `supercritical` answer stands at or above `decider.min_confidence`,
  and a critical task that still fails its tests after the fix passes is rerun once as supercritical before you are asked.
- Codex without Claude: `gpt-6.2-sol` writes standard work, `gpt-6.1-terra` reviews it and a human checks. Before, Terra
  wrote and Sol reviewed.
- `gpt-6.1-terra` goes before `gpt-6-luna` for trivial, scout, style review and docs work.
- `/smart-task` results list every model that wrote code in `writers`.
- Gemini models leave the default implementation and review rows. Their `models` entries stay, so project rows that name them
  keep working.

### Upgrade notes
- A project config that pins `implementation`, `review` or `architecture` rows keeps the old routing. Run
  `engine_state.py status` to see the pinned rows, then remove them and any copied `models` scores.
- To lower Opus's supercritical effort, set `"model_effort": {"opus": "<effort>"}` in `routing.review.supercritical` and
  `routing.architecture.supercritical`.
- If you set a supercritical row to `"effort": "ask"`, a run may now ask for an effort, or stop when headless, because the
  decider picked the tier.

## 0.31.0 - 2026-12-23

### Added
- `engine_state.py status` names the routing rows whose own `models` differ from the plugin defaults and so do not
  follow them after plugin updates.

## 0.30.2 - 2026-12-23

### Fixed
- A list or object inside a routing row's `models` is now reported as an invalid config instead of crashing with
  `TypeError`.

## 0.30.1 - 2026-12-23

### Fixed
- A project routing row that sets its own `models` no longer inherits a default `model_effort` entry for a model
  outside its list, which made the whole config invalid.

## 0.30.0 - 2026-12-22

### Added
- `/cost-aware-orchestrator:handoff save` writes the current task's objective, completed work, decisions, remaining
  work and tier to a local file; `resume` continues it in a new session and says whether the branch or working tree
  changed. It works with Claude alone and adds nothing to the conversation until it is used.

## 0.29.0 - 2026-12-22

### Changed
- The context status line segment shows the model, the folder and a colored ten-block bar, such as
  `Opus 5.6 │ my-project █░░░░░░░░░ 14%`: green, yellow from 50%, orange from 65%, blinking red with a 💀 from 80%.
  Installed segments change with the update; there is no need to run setup again.

## 0.28.0 - 2026-12-22

### Added
- `/cost-aware-orchestrator:setup` offers a status line segment with the model and context usage, such as
  `Opus 5.6 | context 14% used`, in every engine setup. It costs no tokens. Run setup again to add it.

### Changed
- Setup separates the status line segments with ` | `, including Codex activity.

## 0.27.6 - 2026-12-22

### Added
- `engine_state.py status` warns when the cached OpenRouter model list lacks a routed model (the router then does
  not use it through OpenRouter),
  names the rows it affects, and says when the list is a week old or more.

### Fixed
- OpenRouter research sends the routed effort to every model that accepts one, judged by OpenRouter's catalog
  instead of the model's name. Run `/cost-aware-orchestrator:engine-status` once after updating to record it.

## 0.27.5 - 2026-12-22

### Fixed
- The cached OpenRouter model list now includes decisions models. OpenRouter's plain `/models` lists only text
  models, so the Jev decider was never picked and every decision fell to the next model in the row.
  After updating, run `/cost-aware-orchestrator:engine-status` once: it now refreshes the cached list.

### Changed
- `research.supercritical` runs `gpt-6.3-astra` at `medium`: top models go higher only when the user names an effort.
- The `AI_CONTEXT.md` template tells agents to commit only when asked.

## 0.27.3 - 2026-12-20

### Changed
- `/setup` checks for the Codex CLI when `OPENROUTER_API_KEY` is set, and offers its install before the engine question
  (non-Anthropic OpenRouter models need it; no login is needed).

## 0.27.2 - 2026-12-20

### Fixed
- OpenRouter runs send the task prompt on stdin instead of as a command argument. A task file over
  Linux's 128 KiB argument limit used to crash the runner before the model call.

## 0.27.1 - 2026-12-20

### Changed
- `/setup` offers Claude and OpenRouter as its own option. OpenRouter needs the Codex CLI installed, not
  logged in or subscribed; that option writes `engines.codex` false. The README and the setup flow say so.

## 0.27.0 - 2026-12-20

### Added
- `docs_sync.doc_updater` (default `true`): `false` skips the doc-updater pass after a non-trivial task
  in `/smart-task`, the session's docs step and the workflow's Docs phase. `docs_check.py` validates it.

### Changed
- `/setup` works for Claude Code alone: one engine question (Claude only is the default when Codex is
  not installed), no Codex or OpenRouter steps unless chosen, and one docs question (Full, Notices only,
  or Off) that writes `docs_sync.stop_hook` and `docs_sync.doc_updater`.
- The README describes the five task types and the pipeline each runs, with the Claude-only defaults.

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
