# claude-orchestrator

A Claude Code plugin (`cost-aware-orchestrator`) that makes Claude Code spend tokens
and quota deliberately:

- **Five task types**: every task is classified as **trivial, standard, complex, critical or
  supercritical**, and each type runs its own pipeline: which helpers run, which model implements,
  which model reviews, and whether the docs are updated afterwards. See [Task types](#task-types).
- **Cost-aware routing**: each task goes to the cheapest model and effort that is sufficient for its
  type. The main model classifies it from the conversation, with a keyword safety floor.
- **Claude Code alone is enough**: with only Claude Code, every role runs on Claude models. Codex and
  OpenRouter are optional extra engines, and setup skips them unless you choose them.
- **Tiered subagents**: `scout` (haiku/low), `implementer` (sonnet/medium by default),
  `architect` (opus/high), `reviewer`, `style-reviewer` (haiku/low), `doc-updater` (haiku/low)
  and `researcher`. The review agent was called `verifier` before 0.18.0: permission rules naming
  `cost-aware-orchestrator:verifier` must use `reviewer`.
- **One call per step**: `scripts/orchestrate.py step` routes a step, runs it on Codex or
  OpenRouter (falling back on a limit), keeps the full output on disk and returns about ten
  lines of JSON; Claude steps come back as the agent call to launch.
- **Split plans**: when the architect splits a planned task into sub-tasks, `orchestrate.py plan` checks
  the list and stores it; each sub-task runs at its own tier (down to standard), one after another, and
  one review at the overall tier checks the whole change.
- **Quota fallback**: when an engine is near or at its limit, the remaining work goes to another usable
  engine through a resumable handoff.
- **Capability-based review**: the reviewer is the cheapest model in the task's review row that is at
  least as capable as the implementer (or within 4 points when the row has none stronger), and never the
  model that implemented.
- **Optional docs sync**: a Stop hook flags instruction docs that a change left stale, and a cheap
  `doc-updater` pass can fix them after each task. Setup asks whether you want either.
- **Usage tracking**: reads remaining Claude, Codex and OpenRouter quota from local files (status line
  input, Codex session logs, OpenRouter spend cache) and routes before an engine runs out.

No API keys, OAuth tokens or secrets are stored. Network access only happens through your local
`claude` and `codex` CLIs and, when you enable OpenRouter, the OpenRouter runner, setup and status
commands. Hooks never use the network.

## Requirements

- Claude Code with plugin support. `/smart-task` uses the Workflow tool when your account has it;
  otherwise it runs the same steps inline with regular subagents.
- `python3` (3.11+ recommended; the scripts also run on 3.8+), `bash`, `git`.
  The hooks call Python by the exact name `python3`, so `python3 --version` must print a version.
- On Windows, use WSL with `python3` installed inside it: some OpenRouter job control needs Unix. A
  "Python was not found; run without arguments to install from the Microsoft Store" hook error means
  `python3` is only the Windows placeholder, even if `python` or `py` works.
- Optional: a Codex subscription, through the [Codex CLI](https://github.com/openai/codex) logged in (`codex login`).
- Optional: an [OpenRouter](https://openrouter.ai) account and API key. OpenRouter's non-Anthropic models run
  through the Codex CLI: the CLI must be installed, but it needs **no login and no Codex subscription**. Anthropic
  models (such as Fable) run through headless Claude Code and need only the key.

## Installation

```text
/plugin marketplace add StefanosFafalios/claude-orchestrator
/plugin install cost-aware-orchestrator@claude-orchestrator
```

For local development: `claude --plugin-dir /path/to/claude-orchestrator`.

## Setup

Run once per project:

```text
/cost-aware-orchestrator:setup
```

Setup asks before every change, in this order:

1. **Python** check.
2. **Engines**, one question: **Claude only** (the default when Codex is not installed), **Claude and
   Codex** (Codex subscription, needs a login), **Claude and OpenRouter** (needs the Codex CLI installed,
   no login), or **Claude, Codex and OpenRouter**. Options that this machine cannot support are not
   offered. If `OPENROUTER_API_KEY` is set and the Codex CLI is missing, setup says first that non-Anthropic
   OpenRouter models need it. Claude only writes `"engines": {"codex": false, "openrouter": false}`. That option
   writes `"codex": false` and turns OpenRouter on in step 6. Setup then does not mention Codex again.
3. **Usage tracking**: saves the Claude status line input, so routing sees your Claude quota. It also
   offers a status line segment with the model and context usage (see [Usage tracking](#usage-tracking)).
   Codex tracking and its status line segment are offered only when Codex was chosen.
4. **Project config**: creates `.claude/orchestrator.config.json` and proposes the test, lint and
   typecheck commands it finds in the project.
5. **Instruction files**: moves the instructions into one shared file (`docs/AI_CONTEXT.md`) and
   points `CLAUDE.md` and `AGENTS.md` at it. Rules, skills and agents get one shared copy.
6. **OpenRouter** (only if you chose it in step 2): key storage, yearly budget and caps.
7. **Docs sync and update** (optional, one question): see [Docs sync and updates](#docs-sync-and-updates).
8. **Git hygiene**: adds the runtime state files to `.gitignore`.
9. A final status check and summary: the engines in use, usage tracking, the docs mode and any empty
   config values.

### Setup examples

A typical Claude Code only project. The wording varies, but the questions and their order are the same:

```text
> /cost-aware-orchestrator:setup
Python 3.12: ok
Codex: installed, not logged in. Which engines should orchestration use?
  1. Claude only (recommended here)
  2. Claude and Codex (run `! codex login` first)
  3. Claude and OpenRouter (no Codex login needed)
  4. Claude, Codex and OpenRouter (run `! codex login` first)
> 1
Usage tracking: Claude status line not saved yet. Add the save step in front of
  your status line command? (shows the before and after first)
> yes
Show context usage in the status line, e.g. "Opus 5.6 │ my-project █░░░░░░░░░ 14%"? > yes
Create .claude/orchestrator.config.json with default settings? > yes
Detected test "pytest -q", lint "ruff check ." (pyproject.toml). Write these? > yes
Instruction files: AGENTS.md and CLAUDE.md point to docs/AI_CONTEXT.md. Apply? > yes
Docs sync and update:
  1. Full: Stop hook blocks stale docs; doc-updater runs after each task
  2. Notices only: Stop hook shows notices; doc-updater runs after each task
  3. Off: no Stop hook, no doc-updater (recommended without instruction docs)
> 1
Summary: engines Claude only; usage tracking on for Claude; docs Full;
  empty config values: typecheck.
```

The config that session writes (only the keys setup changes; the rest comes from the template):

```json
{
  "engines": { "claude": true, "codex": false, "openrouter": false },
  "commands": { "test": "pytest -q", "lint": "ruff check .", "typecheck": "" },
  "docs_sync": { "stop_hook": "block", "doc_updater": true }
}
```

Each docs choice writes these two keys:

| Choice | Config |
|---|---|
| Full | `"docs_sync": {"stop_hook": "block", "doc_updater": true}` |
| Notices only | `"docs_sync": {"stop_hook": "report", "doc_updater": true}` |
| Off | `"docs_sync": {"stop_hook": "off", "doc_updater": false}` |

**Adding OpenRouter or Codex later.** For OpenRouter, install the Codex CLI (`npm install -g @openai/codex`);
no login is needed. Then rerun `/cost-aware-orchestrator:setup` and choose option 3, or turn it on afterwards
with `/cost-aware-orchestrator:openrouter on` once the key is set. For a Codex subscription, log in
(`codex login`) and choose option 2 or 4, which writes `"engines": {"codex": true}`. Setup asks for a yearly
allowance and writes the caps. For example, a yearly allowance of $120 gives:

```json
{
  "engines": { "claude": true, "codex": true, "openrouter": true },
  "openrouter": {
    "budget": { "yearly_usd": 120, "monthly_usd": 10, "weekly_usd": 4.62, "daily_usd": 0.99, "per_run_usd": 1 }
  }
}
```

The key itself goes in your shell profile (`export OPENROUTER_API_KEY=...`), never in the config.

**Changing a choice later.** Edit the project config directly; the keys above are the whole interface.
For example, to move from Full to notices only:

```json
{ "docs_sync": { "stop_hook": "report" } }
```

A mistyped `stop_hook` value makes the Stop hook print a one-line error (the values are `block`, `report`
and `off`), and orchestration continues. A `doc_updater` value other than `true` or `false` is reported the
same way, and the doc-updater pass stays off until it is fixed.

## Task types

Every prompt is classified into one of five types. The classification uses the rubric below, the
conversation, and a keyword floor for risky words. The type decides the pipeline, the models and
the review.

| Type | What it is | Examples | Who implements | Who reviews |
|---|---|---|---|---|
| **trivial** | A small, well-defined edit or a conversational/git request | typo, rename, one-line or config change, commit or push | the session itself at the lowest effort (haiku on Claude) | no model review; tests and lint gate the change |
| **standard** | A well-defined change in a few files | a feature with tests, a small refactor, docs | sonnet at medium effort | the cheapest model at least as capable as the implementer (opus on Claude-only), plus a style review |
| **complex** | Several components, an unclear root cause, or design work | multi-file debugging, a new module, an API change | sonnet at high effort, after an architect plan | the cheapest model at least as capable as the implementer (opus at high effort on Claude-only), plus a style review |
| **critical** | Security, auth, data or schema, payments, production, or irreversible actions | auth flow, migration, payment code, production config | sonnet only, at high effort, after a mandatory architect plan | the cheapest model at least as capable as the implementer (opus at high effort on Claude-only), plus a style review |
| **supercritical** | Needs reasoning beyond known solutions: novel algorithms, or a root cause that defeated a critical attempt | an unknown race condition, a new algorithm | **never the whole task**: opus at xhigh effort plans and splits the work, and each sub-task runs at its own tier (critical at most) | opus at xhigh effort (fallbacks: GPT-6.3-astra on Codex, or OpenRouter after your yes), plus a style review |

Routing never downgrades a critical task. Each type sets a model per role, and the defaults are listed in
[Default models](#default-models). Supercritical planning and review run opus at `xhigh`, and its fallbacks at `medium`,
unless you name an effort (see [Supercritical tier](#supercritical-tier)).

### Pipeline by type

Each step runs only for the types marked. The models shown are the ones a Claude-only setup uses
(from the default routing rows); with Codex or OpenRouter, the [default models](#default-models) apply.

| Step | trivial | standard | complex | critical | supercritical |
|---|---|---|---|---|---|
| Classify (decider, or the session) | yes | yes | yes | yes | yes |
| Scout: find files and impact (haiku, low) | no | yes | yes | yes | yes |
| Research: outside facts, when the classifier flags them | no | yes | yes | yes | yes |
| Architect plan (opus, high) | no | no | yes | required | required (opus, xhigh) |
| Split into sub-tasks (each at its own tier) | no | no | if the architect splits | if the architect splits | if the architect splits |
| Implement | haiku, low | sonnet, medium | sonnet, high | sonnet, high | each sub-task, at its own tier |
| Tests (if a test command is set); one fix pass on red | yes | yes | yes | yes | per sub-task |
| Lint (if a lint command is set) | gate: a failure asks you | its output goes to the style reviewer | same | same | same |
| Model review (main reviewer) | no | opus, medium | opus, high | opus, high | opus, xhigh |
| Style review (haiku, low) | no | yes | yes | yes | yes |
| Docs pass (doc-updater, haiku, low; if `doc_updater` is on) | no | yes | yes | yes | yes |

**trivial.** The session handles it directly at the lowest effort. Nothing else runs: no scout,
research, plan, review or docs pass. The configured lint command takes the place of a model review, and
a lint failure stops the task for you.

**standard.** Scout, then research if the classifier flagged outside facts, then the implementer. Tests
run next, with one fix pass on red tests. The main reviewer and the style reviewer run in parallel. The
docs pass runs last, if it is enabled.

**complex.** The same as standard, with an architect plan first (opus at high effort on Claude-only). The
architect may split the work into sub-tasks. Each sub-task runs at its own tier, one after another, and
one review at the overall tier checks the whole change.

**critical.** Scout and the architect plan are required, and research runs when the classifier flags outside facts. Only sonnet
writes code (opus may take over a failed fix), and opus reviews it. If Claude is out of quota, OpenRouter, when set up,
runs sonnet after your yes; otherwise the run stops for a human. Human review is required when an engine is
constrained. If the tests still fail after the fix passes, the session reruns the task once as supercritical.
You check that rerun when opus took over a fix in the failed run, because it cannot review its own code.

**supercritical.** Opus plans and maps the work into sub-tasks, each of which runs at its own
tier (critical at most). Opus then reviews the result; it never implements at this tier. It runs at `xhigh`
unless you name an effort with `engine_state.py set-effort`. All of this runs on the Claude subscription, so a
Claude-only setup needs no other engine. While Claude is constrained, Codex runs GPT-6.3-astra; when no subscription
can serve the step, OpenRouter offers opus, then Fable, after your yes. Both top models (Fable, GPT-6.3-astra) run at
`medium`.

### Default models

The shipped defaults list models in preference order; each engine uses the first one it can serve.

| Role | Full setup (Claude, Codex, OpenRouter) | Claude only |
|---|---|---|
| trivial implementation | deepseek-v4.1-flash, mistral-5-nano, muse-ember-1.1, haiku, mistral-5-flash, gpt-6.1-terra, gpt-6-luna (low) | haiku, low |
| standard implementation | sonnet, gpt-6.2-sol (medium) | sonnet, medium |
| complex implementation | sonnet, gpt-6.2-sol (high) | sonnet, high |
| critical implementation | sonnet (high) | sonnet, high |
| standard review | gpt-6.1-terra, sonnet, gpt-6.2-sol, opus (medium) | opus, medium |
| complex review | sonnet, gpt-6.2-sol, opus (high) | opus, high |
| critical review | sonnet, gpt-6.2-sol, opus (high) | opus, high |
| supercritical review | opus, fable, gpt-6.3-astra (medium; opus at xhigh) | opus, xhigh |
| architect (complex, critical) | opus, gpt-6.2-sol (high) | opus, high |
| supercritical planning | opus, fable, gpt-6.3-astra (medium; opus at xhigh) | opus, xhigh |
| scout, style review, docs | haiku-class models, then gpt-6.1-terra, gpt-6-luna (low) | haiku, low |
| research (standard / complex / critical) | haiku, gpt-6.1-terra, sonar / sonnet, gpt-6.2-sol, sonar-reasoning-pro / opus, gpt-6.2-sol, sonar-deep-research | haiku, low / sonnet, medium / opus, high |

The review rule still applies: the reviewer is never the implementer's model, and is at least as capable as
the implementer (within 4 points when the row has none stronger). These are defaults; change any row in
the project config (see [Routing policy](#routing-policy)).

**Codex without Claude:** gpt-6.2-sol writes standard and complex work. gpt-6.1-terra reviews standard work and a human
checks it; complex work has no model reviewer, so a human reviews. Codex serves no critical implementer, so critical
work stops for you.

## How it works

On every prompt a local hook reads quota state and supplies per-tier routes and a keyword
safety floor. The model classifies using the rubric and conversation, then follows the selected route.
The injected policy ranks those routes above the agent's own defaults about delegating (never above approvals,
permissions, safety or your instructions). At standard tier or above, a step the session does itself although its row
names an agent or engine is announced as `inline: <role>, <reason>`. It never reviews its own code inline.
With OpenRouter set up, healthy and within budget, the hook instead has the model save the prompt
to a file with the Write tool and run `decide_route.py --prompt-file <file>`: one cheap OpenRouter
call (the `routing.decider` row) picks a tier, never below the keyword floor. A `supercritical` answer stands only at or
above `decider.min_confidence`; below it the task runs as `critical` and the suggestion is in the reason. That tier is itself a floor: the model raises it from conversation
context, and approvals keep the approved tier. Any failure (exit 3) hands classification back
to the session model; a Jev answer that is unusable, or an HTTP 400 or 404 from its endpoint, also tells the owner to open a GitHub issue on the plugin's repository (`https://github.com/StefanosFafalios/claude-orchestrator/issues`). When the decider's confidence is below `decider.min_confidence`
(default 0.9), the session asks you to choose between its tier and the alternative.

```mermaid
flowchart TD
    P[UserPromptSubmit hook<br/>routes + keyword safety floor] --> Q{Question?}
    Q -- yes --> ANS[Answer directly<br/>no agents, no other engine]
    Q -- no --> T{Model classifies<br/>rubric + safety floor}
    T -- trivial --> TRIV[Handle directly<br/>lowest effort, lint gate, no model review]
    T -- standard / complex / critical / supercritical --> ST[Read engine state<br/>Claude, and Codex or OpenRouter if set up]
    ST --> R[route_engine.py<br/>engine + model + effort per tier]
    R --> NONE{Any engine<br/>available?}
    NONE -- no --> ASK[Stop and ask the user]
    NONE -- "yes, all constrained" --> ATOM[One atomic task only<br/>human review required]
    NONE -- yes --> PRE[standard: scout, research if flagged<br/>complex: + architect plan, may split<br/>critical: scout + architect required<br/>supercritical: opus plans and splits]
    ATOM --> IMPL
    PRE --> IMPL{Implementation<br/>engine}
    IMPL -- Claude --> CI[implementer agent<br/>may re-tier up/down once]
    IMPL -- "Codex / OpenRouter" --> CX[orchestrate.py step<br/>handoff, wrapper, compact result]
    CI -. "re-tier (handoff keeps done work;<br/>critical never downgrades)" .-> R
    CI --> X{"Usage limit (exit 42)?<br/>exit 43 = paused, ask you"}
    CX --> X
    X -- yes --> FB{Another engine<br/>allowed and has attempts?}
    FB -- no --> ASK
    FB -- yes --> LIM[Mark engine limited<br/>hand remaining work over<br/>handoff: Do not redo]
    LIM --> TEST
    X -- no --> TEST{Test command<br/>configured?}
    TEST -- no --> REV
    TEST -- yes --> OK{Pass?}
    OK -- no --> FIX[One fix pass, same engine<br/>then another engine / higher tier<br/>then stop and ask<br/>critical: one supercritical rerun first]
    FIX --> OK
    OK -- yes --> REV
    subgraph REV [Review]
        MR[Main review: cheapest model for the type's review row<br/>never weaker than implementer, never the same model]
        SR[style review, cheapest model<br/>skipped if its engine is constrained<br/>or review.split is false]
    end
    REV --> DOCS{docs_sync.doc_updater on?}
    DOCS -- yes --> DU[doc-updater: AI instruction docs, if needed<br/>skipped when a human must review]
    DOCS -- no --> DONE
    DU --> DONE[Report result]
```

Trivial tasks skip the scout, research, plan, review and docs steps. Their lint gate sits where the
review would be.

## Usage tracking

Routing uses real quota numbers when they are available locally (no network):

| Engine | Source |
|---|---|
| OpenRouter | the spend cache written by `openrouter_budget.py` and the runner (`/api/v1/key`), paced against your caps; with a management key file, the account credits (`/api/v1/credits`) |
| Codex | the newest session log in `~/.codex/sessions/` that has `rate_limits` windows (5-hour and weekly) |
| Claude | `~/.claude/statusline-input.json`, saved by your status line (`rate_limits.five_hour` / `seven_day`) |

The prompt hook, `route_engine.py` and `engine_state.py status` sync these on every
call. The tightest active window sets `remaining_pct`. A window past its reset time
counts as unused, so a `limited` engine recovers on its own. A newer manual
`engine_state.py set` or `mark-limit` wins over an older observation. For Claude,
`/cost-aware-orchestrator:setup` adds one save step in front of your existing status line
command. Turn syncing off with `"usage_sync": false`.

Setup can also add a context segment to the status line, such as `Opus 5.6 │ my-project █░░░░░░░░░ 14%`. The bar is green, yellow
from 50%, orange from 65% and blinking red with a 💀 from 80%. It is always visible, shows Claude Code's own
`context_window.used_percentage`, and costs no tokens: nothing reaches the conversation. The bar appears once
Claude Code reports usage, and setup skips it when your status line already
shows context usage. Projects set up earlier get it by running setup again.

## Per-project setup

On the first nontrivial task in a project without config, Claude asks:
"Create .claude/orchestrator.config.json with default orchestration settings?" Say yes
to copy `templates/orchestrator.config.json`, then fill in your commands:

```json
{
  "commands": { "test": "pytest -q", "lint": "ruff check .", "typecheck": "mypy src" }
}
```

Project config overrides only the fields it contains. Everything else comes from the
plugin defaults. Unknown fields are ignored. Invalid JSON stops orchestration with a
clear error.

Add the runtime state to the project's `.gitignore`:

```gitignore
.claude/engine-state.json
.claude/orchestrator/
```

### Shared rules, skills, commands and agents

Each kind of project knowledge has one copy that Claude and Codex (and OpenRouter, which runs
through Codex) both read. `/setup` shows the plan from `scripts/agent_files.py` and applies it on
your yes; after adding a rule, skill, command or agent, run the plugin's `scripts/agent_files.py --apply` again.

| Kind | The one copy | How each engine reads it |
|---|---|---|
| Rules | `docs/agents/rules/<name>.md`, `paths:` globs in the frontmatter | Claude through a `.claude/rules/` link, loaded when it touches a matching file; Codex and OpenRouter in the `## Project rules` section of their briefs and handoffs |
| Skills | `.agents/skills/<name>/SKILL.md` | Claude through a `.claude/skills/` link; Codex natively (`$name`) |
| Commands | converted to skills | Claude keeps `/name`; Codex runs `$name`, only when asked by name (`agents/openai.yaml` turns implicit use off; rerunning `/setup` adds it to skills converted before 0.24.2) |
| Agents | `.claude/agents/<name>.md` | Codex gets `.codex/agents/<name>.toml`, generated with a "generated from" header; a `tools:` list without an editing tool becomes a read-only instruction (Codex cannot give one agent its own sandbox) |

A Claude-only project still gets the shared copies (Claude reads them through the links). The Codex
files are generated only when Codex is in use.

Nested `AI_CONTEXT.md` files (package rules) reach Codex and OpenRouter briefs the same way, for the
files the brief names. `scripts/doc_rules.py match FILE...` prints the rules and nested contexts for
some files. The docs check reports a generated Codex agent that no longer matches its Claude file,
and the `Stop` hook blocks on it once each time it drifts. Conflicts (the same name on both sides, a hand-written Codex
agent, a nested command, a managed folder that is itself a link) are reported and never touched; commands and skills that use Claude-only
syntax (`$ARGUMENTS`, `!` shell lines, `@file`) are listed for you to check under Codex. Where git
checks out symlinks as plain files (Windows without symlink support), Claude gets no shared rules
or skills.

Every session loads the shared `AI_CONTEXT.md` in full, so `/setup` offers to split one over 150 lines
into a short router (a working routine and a table of which doc to read when) plus reference docs in
`docs/agents/` and path-scoped rules. A `docs/agents/change-recipes.md` gives each common kind of change
its file checklist; the scout returns the matching one.

## Docs sync and updates

The docs part has two independent switches. Setup asks for both at once, in one question, and
you can change them later in `.claude/orchestrator.config.json`:

| Choice in setup | `docs_sync.stop_hook` | `docs_sync.doc_updater` | What happens |
|---|---|---|---|
| **Full** | `"block"` | `true` | The Stop hook blocks a turn that leaves an instruction doc stale, and the doc-updater fixes the docs after each non-trivial task that passes its tests and review |
| **Notices only** | `"report"` | `true` | Stale docs get a one-line notice, not a block; the doc-updater still runs |
| **Off** | `"off"` | `false` | No Stop hook and no doc-updater pass; the docs are yours to update, or run `/cost-aware-orchestrator:docs-sync` |

Setup recommends **Off** for a project without instruction docs. Both checks read the git diff, so
outside a git repository they do nothing.

**Doc updates.** After a non-trivial task passes its tests and review, a cheap `doc-updater`
pass checks whether the AI instruction docs (`AI_CONTEXT.md`, `CLAUDE.md`, `AGENTS.md`,
`docs/agents/` docs, project skills and agents) still describe the code, and makes the smallest
fix if not. It never touches the README, other docs, code or config (it lists README-type docs
that may need you as `user_docs`), and never commits. Trivial tasks never run it.

**Docs sync check.** The `Stop` hook runs `scripts/docs_check.py` after every turn. It compares
the working tree with the commit the prompt started from (the last commit if none was recorded) and blocks the turn when the change left an instruction
doc stale: a doc citing a path this change removed (up to three times, then it hands over to
you), or a doc that names or owns a changed file (once per doc per session; the message sends more than one doc,
or a fix that needs reading, to the cheap `doc-updater` and keeps only a one-line fix inline). Older dead paths
in untouched docs get a one-line notice. A doc owns files through a `## Doc ownership` table
(`` | `glob` | AD or M | `doc`, ... | ``) or a `Written from` line naming its sources. Projects
without instruction docs, without git, or with `"stop_hook": "off"` or `"automatic": false` are never blocked. Other `docs_sync` keys:
`docs` and `ref_docs` (extra doc globs), `roots` (directories docs cite paths from),
`allow_missing`, `ignore`, `uncovered_ignore`, `generic_basenames`, `coverage_hint` and `lists`. When more
changed files than `coverage_hint` (default 10, `0` for never) have no doc, the hook suggests the coverage
audit once per session. `/cost-aware-orchestrator:docs-coverage` runs it: `docs_check.py coverage` collects the
evidence over the last 6 months (code no doc covers, commits per directory, env vars, CI jobs, compose services
and `lists` entries no doc names, new files beside a doc's `Written from` sources), the scout groups the commit
subjects into kinds of change, and the session proposes the smallest home for each gap and writes only what
you approve. A `lists` entry (`{"files": "<glob>", "pattern": "<regex with one group>", "docs": [...]}`)
names a list the docs must keep complete. For a project without its first instruction docs,
`/cost-aware-orchestrator:docs-coverage --baseline` (offered by `/setup`) scouts the project and proposes a lean
set: the router always, other docs only where the project gives them material, plus enhance and trim rows for docs
that exist; it writes only what you approve. The evidence never reads `.env*` files, so env var names that appear
only in a `.env.example` are not candidates. After pulling or merging
other people's commits, run `/cost-aware-orchestrator:docs-sync --since ORIG_HEAD`. Every docs pass
(`/smart-task`, the session's last step, `/docs-sync`) starts from this report; `doc-updater` lists the
docs it verified unchanged and the README-type docs it leaves to you (`user_docs`).

## Example commands

```text
/cost-aware-orchestrator:setup
/cost-aware-orchestrator:smart-task Implement retry handling for webhook failures and update tests
/cost-aware-orchestrator:engine-status
/cost-aware-orchestrator:docs-sync          # or --since ORIG_HEAD after a pull
/cost-aware-orchestrator:docs-coverage      # find what no doc covers; writes only what you approve
/cost-aware-orchestrator:handoff save       # then /clear, and: handoff resume
/cost-aware-orchestrator:session-usage
/cost-aware-orchestrator:reset-engine-state
/cost-aware-orchestrator:openrouter on    # or off; needs OPENROUTER_API_KEY to take effect
```

`handoff` lets you stop on your own terms, for example when the context fills up. `save` writes the objective, tier,
completed work, decisions, remaining work and latest test result to `.claude/orchestrator/handoffs/saved/<task-id>.md`.
After `/clear` or in a new session, `resume` lists the saved handoffs (or takes a task id), shows the objective and
remaining work, says whether the branch, commit or uncommitted changes differ, and continues at the saved tier or higher.
Your code stays in the working tree: the file is notes, not a backup.

The `request-feature` skill activates when you want orchestration behavior the plugin
lacks: it checks existing features, then files a generic issue on the plugin's
GitHub repository with `gh` (never project-specific details).

Without a command, the policy still applies to every prompt:

| Prompt | Type | Behavior |
|---|---|---|
| "Fix this typo" | trivial | handled directly at the lowest effort; lint gates it |
| "Add tests for this module" | standard | scout, then sonnet at medium with the implementer; reviewed by opus on Claude-only |
| "Debug this intermittent failure" | complex | scout, architect if the cause is unclear, sonnet at high; reviewed by opus at high on Claude-only |
| "Refactor authentication and add tests" | critical | architect plan required; only sonnet implements; opus reviews |
| "Design a new scheduling algorithm that beats the current one" | supercritical | opus at xhigh plans and splits; sub-tasks run at their own tiers; opus reviews |
| "What does this function do?" | (question) | answered directly; no workflow |

## Routing policy

Routing is driven by a **capability map** (see [Capability map](#capability-map)). The
tiers and their default shape are in the [Pipeline by type](#pipeline-by-type) and
[Default models](#default-models) tables above. In short:

| Type | Implements on | Notes |
|---|---|---|
| trivial | cheapest sufficient model, low effort | inline on Claude by default |
| standard | mid-size model, medium effort | |
| complex | mid-size model, high effort | may escalate a tier |
| critical | sonnet, high effort | architect plan required; opus reviews; while Claude is out, sonnet runs on OpenRouter after your yes, else it stops for a human |
| supercritical | never (see [Supercritical tier](#supercritical-tier)) | opus at xhigh plans, maps tasks and reviews |

Each routing row lists models in preference order (always a list, even for one model);
each engine uses the first one it can serve (for Codex, from its local model cache; for
OpenRouter, from the cached `/models` list). A row may add `"model_effort": {"<model>": "<effort>"}`
to give a listed model its own effort instead of the row's.
A project row that sets its own `models` keeps only the default `model_effort` entries for models in that list.
`engine_state.py status` names the rows whose own `models` differ from the default, which plugin updates do not reach.
Optional type sub-rows route clear `frontend`, `debug`, `refactor`, `tests` or `docs` work; unknown types use the tier row.
For example, `routing.implementation.complex.types.frontend` can be:

```json
{"models": ["sonnet", "haiku"], "effort": "high", "model_effort": {"haiku": "low"}}
```

Type rows require `models` and `effort`; `model_effort` is optional.

How the rows are used, in short (the full rules, including fallback and effort precedence, are in
[`routing-policy.md`](skills/cost-aware-orchestration/references/routing-policy.md)):

- **Adaptive split.** Standard and complex tasks are shared between healthy Claude and Codex in
  proportion to each engine's headroom; the same prompt in a session always routes the same way.
  Without Codex there is nothing to split.
- **Re-tiering.** The scout or the implementer may correct the route once per task; critical is never downgraded.
- **Review.** The reviewer is the cheapest model in the row at least as capable as the implementer (within 4
  points when the row has none stronger) and never the model that implemented. Trivial tasks get no model review. A cheap
  `style-reviewer` covers standards and reduction (`review.split: false` merges it into the main review).
- **Test gate.** A failing test run gets one fix pass, then one try on another engine or, for complex and
  critical work without one, on opus; then it stops and asks you. A critical task is first rerun once as supercritical.
  Once opus has written code, no model is strong enough to review it alone, so a human checks.

**Subscriptions first.** Claude and Codex are prepaid, so they are always tried first, in row
order. OpenRouter bills per token and is never used without your yes: when no subscription
can serve a step (critical work while Claude is limited), or every subscription that does is at or below
`thresholds.openrouter_ask_pct` (5%) remaining, the route carries an `openrouter_offer` and the
session asks you: OpenRouter, the nearly-out subscription, or stop. A yes
(`engine_state.py approve-openrouter --task-id <id>`) covers that task for 12 hours, except its reviewers: an OpenRouter reviewer (main or style) is always
asked for separately (`--role review`). Headless runs
(`/smart-task`) never ask, so they never use OpenRouter without a stored yes. No offer
appears while an OpenRouter run is paused over budget, or when `fallback.claude_to_openrouter`
(or `codex_to_openrouter`) is `false` for every subscription serving the step. The cheap
OpenRouter decider runs on a standing yes. When all are constrained, the engine with the most remaining quota does one atomic task and a human
reviews. Full table:
[`skills/cost-aware-orchestration/references/routing-policy.md`](skills/cost-aware-orchestration/references/routing-policy.md).

Tune it per project:

```json
{
  "routing": { "implementation": { "standard": { "models": ["sonnet"], "effort": "medium" } } },
  "balance": { "mode": "adaptive", "routes": ["standard", "complex"] }
}
```

Legacy `defaults`, `codex.tiers` and `codex.default_model` keys are ignored (the hook
names any it finds); put those choices in `routing` rows instead. Set
`"balance": {"mode": "off"}` to send each route to the engine of its first-listed
model, so the others work only as fallbacks and reviewers.

## Supercritical tier

For work beyond known solutions (novel algorithms, root causes that defeated a critical attempt). Opus plans, maps
the work into tasks and reviews; it never implements here, and each task runs on its own tier. It runs at `xhigh`
unless you name an effort. To lower the default, set `"model_effort": {"opus": "<effort>"}` in the project's
`routing.review.supercritical` and `routing.architecture.supercritical` rows.

A task enters this tier without a question when the decider is at least `decider.min_confidence` sure, when the session
judges that the conversation calls for it, or when a critical task still fails its tests after the fix passes (one
rerun; if that fails too, it stops and asks you). See
[`routing-policy.md`](skills/cost-aware-orchestration/references/routing-policy.md#supercritical).

## Capability map

The default `models` catalog lists each canonical model once, with its name per engine
(for example the Claude alias and the OpenRouter slug for the same model) and one
composite capability `score`; the benchmark evidence, sources, dates and prices behind each
score live in the maintainers' decision log (`map_meta.log`). The `routing` section ranks
models per role (implementation, review, scout, style review, architecture, docs, decider, research)
and tier, with an effort. Every listed model clears that tier's bar, so work is split by
headroom across the engines that can serve one. Because identity is per model, not per
engine, "same model" and "at least as capable" are decided correctly across engines.
A model entry may set `"api": "decisions"` when its OpenRouter endpoint answers typed questions
(`/api/v1/decisions`, for example `typesafe/jev-latest`) instead of chat completions; such a model
can only be listed in `routing.decider`, and the default `"chat"` is for every text-generating model.
Override any row in your project config. The shipped defaults are a starting point, not a
requirement. Maintainers refresh them with the repo-only `review-models` skill
(`.agents/skills/review-models/`, linked from `.claude/skills/`), which is not shipped with the plugin.

## Web research

When the cheap decider flags that a nontrivial task needs outside knowledge, `/smart-task` runs a
research step before planning on the cheapest healthy engine that can search: the `researcher` agent,
Codex with its search switch, or OpenRouter's `sonar` models. Queries are generic, redacted and capped;
OpenRouter never sees the task text. Failures never block the task. The `Cost:` line a report
prints is not written to the cached spend snapshot, so the cap check can lag until the next `/key`
refresh and several deep-research calls in a row can overshoot a cap.

## OpenRouter

OpenRouter is an optional pay-per-token engine, **off by default**. Without it, behavior
is the same as before. It is enabled when `engines.openrouter` is `true` and the key
environment variable (default `OPENROUTER_API_KEY`, configurable as `openrouter.key_env`)
is non-empty. When enabled it takes a share of work like any healthy engine.

**Setup.** Run `/cost-aware-orchestrator:setup` and choose OpenRouter in its engine question. It walks
you through creating a key on the OpenRouter site, setting the key's credit limit, and
verifying it. Store the key in your shell profile (`export OPENROUTER_API_KEY=...`),
**never in the project, config, state or chat**.

**Yearly allowance to caps.** You give a yearly USD allowance; setup derives the monthly
cap (yearly / 12, the hard limit on the key), a weekly cap (2x the average week) and a
daily cap (3x the average day) and writes them to the project config. They allow bursts
while the monthly cap keeps the year within budget. The router also paces spend against
the month so the allowance is spread out: ahead of pace makes OpenRouter `near_limit`
(deprioritized), and only a spent cap makes it `limited`. Inspect or refresh with
`python3 scripts/openrouter_budget.py caps|verify|refresh`.

**Account credits (optional).** Set `openrouter.management_key_file` (default unset; the
env var `OPENROUTER_MANAGEMENT_KEY_FILE` overrides it, `~` is expanded) to a file whose first line
that is neither blank nor a `#` comment is a read-only OpenRouter management key. Only
`verify` and `refresh` call `GET /credits` with it; hooks read the cached balance, so a top-up or spend
is seen at the next `verify` or `refresh`. Credits left
below `openrouter.budget.per_run_usd` make OpenRouter `limited` ("out of credits ($X left)");
below `thresholds.openrouter_low_credits_usd` (default 5) it is `near_limit`, so the offer says so.
`engine_state.py status` prints `credits $76.62 left of $100.00 (checked HH:MM)`. It also warns when the
cached model list lacks a routed model, which the router then does not use through OpenRouter, or is a week old or more. A rejected
key is reported as `management key rejected (expired or revoked)` and never blocks a run; a rate
limit or network error keeps the last cached balance. The key is never printed, logged or cached,
and a file readable by other users gets a warning. Without the file nothing changes and no
`/credits` call is made.

**Pause, resume, stop.** `scripts/openrouter_run.py` runs OpenRouter models through the
Codex CLI (your own Codex config is untouched) and polls spend while a run is active. A
spent budget exits **42** (limit, normal fallback). If the daily or weekly cap is exceeded
mid-run, the run is suspended, not killed, and exits **43** ("paused, awaiting your
decision"); you are asked to continue or stop. `openrouter_run.py --resume RUN_ID`
continues it, `--stop RUN_ID` ends it and the remaining work goes through the normal
handoff. A request already in flight when the pause happens still completes and bills.
Each run also pauses once it has spent `openrouter.budget.per_run_usd` (default $1, 0 = off;
resuming grants one more), even without a monthly budget, and Codex compacts its context at
64k tokens with tool outputs capped at 6k, because every agent step resends the whole context.
Anthropic models (`anthropic/*`, e.g. Fable) run through headless Claude Code (`claude -p --bare`)
instead of Codex: it marks prompt-cache breakpoints, so each step reads its context from cache, and
`--bare` authenticates only with the OpenRouter key, never your Claude subscription. `--restricted`
ignores settings files, so no allow rule widens the run. Read-only runs get only Read/Grep/Glob;
write runs get Bash only inside Claude Code's sandbox (no network, confined writes) and no Bash where
that sandbox cannot start (for example inside an already sandboxed shell). The per-run $1 allowance
applies to existing setups too: a long Fable run asks before each further dollar. OpenRouter reviews skip the agent loop: `scripts/review_run.py` sends the request (task plus
diff with context) in one call and refuses requests over about 100k tokens. Agents report in a
short `STATUS/RESULT/EVIDENCE/NEXT` format, since their replies become the session's input.

## Fallback behavior

1. `scripts/claude_with_fallback.sh`, `scripts/codex_with_fallback.sh` and
   `scripts/openrouter_run.py` exit **42** only on usage-limit messages (`usage limit`, `hit your session/weekly limit`,
   `limit reached`, and `resets`/`upgrade` when no auth or network error is present).
   Authentication, permission, network and ordinary errors exit 1 and are never handed off.
   Exit **43** (OpenRouter only) means paused awaiting your decision, never a fallback.
2. On 42, the engine is marked `limited` in `.claude/engine-state.json`. A handoff is
   written to `.claude/orchestrator/handoffs/<task-id>.md` (objective, completed and
   remaining work, diff, failing tests, project commands, constraints, output contract).
   Only the remaining work goes to another usable engine.
   `claude_with_fallback.sh` runs Claude with `--permission-mode acceptEdits` by default
   (edits allowed, shell commands such as tests need approval). Set
   `CLAUDE_PERMISSION_MODE` to change it.
3. Each engine is tried at most once per task. If all hit limits, orchestration stops
   and asks you. With Claude only there is no other engine: a Claude usage limit stops the
   task and asks you, so the status line usage tracking matters most in that setup.
4. To resume an interrupted run, relaunch the workflow with `resumeFromRunId`, or pass
   the saved handoff (`handoff: ".claude/orchestrator/handoffs/<id>.md"`).

Usage tracking (above) switches engines before quota runs out. Without it, record what
`/usage` shows yourself:

```bash
python3 "$PLUGIN/scripts/engine_state.py" set --engine claude --remaining-pct 20   # → near_limit
```

**Codex → Claude**: to let a Codex session hand off to Claude, add this to the project's
`AGENTS.md`:

```markdown
If Codex reports a usage limit mid-task, write a handoff with
`python3 <plugin>/scripts/write_handoff.py --target-engine claude ...` and run
`bash <plugin>/scripts/claude_with_fallback.sh <handoff>`. Exit 42 means Claude is limited too: stop.
```

## Security rules

- No credentials, tokens or user-specific config in the repository or in state. The
  OpenRouter key lives only in your shell environment and is never put on a command line.
- Error messages, diffs and test output are scrubbed of credential-shaped strings
  before they are persisted or handed off.
- Delegated Codex runs default to `--sandbox read-only`. Only implementation uses
  `workspace-write`.
- Hooks read local files only and never call `claude`, `codex`, OpenRouter or the network.
- The dispatch guard only *denies*. It never auto-approves, so your permission rules
  still apply.
- All engines follow
  [`references/coding-standards.md`](skills/cost-aware-orchestration/references/coding-standards.md):
  smallest diff, no commits unless asked, and no agent attribution
  (`Co-Authored-By`, "Generated with") in commits or PRs.

## Updating thresholds

```json
{ "thresholds": { "near_limit_pct": 30 } }
```

An engine whose `remaining_pct` is below `near_limit_pct` is treated as `near_limit`.
Models and efforts are overridden per row under `routing`, e.g.
`{"routing": {"implementation": {"standard": {"models": ["opus"], "effort": "medium"}}}}`.

## Disabling Codex

```json
{ "engines": { "codex": false } }
```

All routing then stays on Claude (and OpenRouter, if enabled). To keep Codex for review
only, override the `routing.implementation` rows without Codex models (`gpt-…`): the
adaptive split shares standard and complex work with a healthy Codex, so `fallback.claude_to_codex: false` alone does not
stop Codex implementing. OpenRouter is disabled the same way (`"engines": {"openrouter": false}`, the default).
To turn off automatic orchestration (the hook
then injects `ORCHESTRATION POLICY DISABLED`, and `/smart-task` still works):

```json
{ "engines": { "claude": false, "codex": false, "openrouter": false }, "automatic": false }
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| `error: invalid JSON in .../orchestrator.config.json` | Fix the reported line and column. Orchestration stays stopped until the file parses |
| `docs_sync.doc_updater must be true or false` (or a `stop_hook` error) | Fix the `docs_sync` value in the project config; setup writes `true`/`false` and `block`/`report`/`off` |
| Stuck on Codex after the Claude quota reset | `/cost-aware-orchestrator:reset-engine-state`, or `engine_state.py set --engine claude --remaining-pct 100` |
| Dispatch denied by `[cost-aware-orchestrator]` | Follow the reason, or add a `Justification:` line for a standard task that needs the architect |
| Codex wrapper exits 1 with "not logged in" | Run `codex login`. This is not a quota failure, so there is no fallback |
| OpenRouter never used | Needs `engines.openrouter: true` and a non-empty key variable in the shell that launched Claude Code (restart it after editing your profile) |
| Codex exits 44 / shows `unavailable` | Logged out, or the `codex` CLI cannot be launched (install it): run `codex login` (update the Codex CLI if sign-in fails), then `/cost-aware-orchestrator:engine-status` or `/cost-aware-orchestrator:reset-engine-state`. A model your account does not support is skipped on its own (`engine_state.py mark-model-unsupported`) until Codex refetches its model list |
| Run exits 43 | Over a daily/weekly cap or the per-run allowance mid-run: `openrouter_run.py --resume RUN_ID` or `--stop RUN_ID` |
| Supercritical run waits for a review | Either opus wrote code in the failed critical run and cannot review its own work: review by hand; Codex (GPT-6.3-astra) or OpenRouter (Fable, after your yes) can add a first pass. Or Claude is out of quota and Codex cannot serve GPT-6.3-astra: wait for the reset, or accept opus on OpenRouter |
| Hook seems silent | Check `claude --debug`. The hook prints JSON with `hookSpecificOutput.additionalContext` |

## Running tests

```bash
python3 -m pytest -q        # offline; workflow scenarios need node
ruff check .
shellcheck scripts/*.sh     # if installed
```

The tests never invoke the real `claude`, `codex` or OpenRouter (the OpenRouter caches are
isolated by env vars and nothing touches the network). The wrappers are exercised with
fake CLIs, and `workflows/smart-task.js` runs under `tests/workflow_harness.mjs` with
mocked agents.

## License

MIT
