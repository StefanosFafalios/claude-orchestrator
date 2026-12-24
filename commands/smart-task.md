---
description: Run a cost-aware, quota-aware implementation workflow
argument-hint: [task]
allowed-tools: Read, Grep, Glob, Bash, Write, Workflow
---

Run the cost-aware orchestration workflow for:

$ARGUMENTS

Steps:
1. Ensure `.claude/orchestrator.config.json` exists; if not, ask
   "Create .claude/orchestrator.config.json with default orchestration settings?" and on
   yes copy it from `${CLAUDE_PLUGIN_ROOT}/templates/orchestrator.config.json`
   (on no, continue with plugin defaults). Do not modify files outside `.claude/`.
2. Classify the task once and pass the result as `classification: {"route": "<tier>",
   "reason": "<why>"}`. If the hook context told you to run `decide_route.py --prompt-file`,
   use that run (do not run it again): its route is a floor you raise from the conversation
   when warranted, never lower. Otherwise, or on its exit 3, classify by the hook rubric with
   the whole conversation, never below the keyword floor. If the decider run says `ask: true`,
   ask the user first (AskUserQuestion: its `route` recommended, then `alternative`, with
   reason and confidence) and pass the chosen route; when you cannot ask, take the higher. (Callers that pass no
   `classification` get the workflow's own decider, then the keyword classifier.)
   When the hook asks for a task type, pass it as `type` in `classification` when clearly applicable; without `type` the tier rows apply.
3. Check engine state: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/engine_state.py" status`.
   If it exits 2 (invalid config), report the error and stop.
4. Run the workflow. Call it by name; if the tool does not know the name, pass
   `scriptPath: "${CLAUDE_PLUGIN_ROOT}/workflows/smart-task.js"` instead:

   ```
   Workflow({
     name: "cost-aware-orchestrator:smart-task",
     args: {
       task: "<the task text>",
       timestamp: "<output of: date -u +%Y%m%dT%H%M%SZ>",
       plugin_root: "${CLAUDE_PLUGIN_ROOT}",
       classification: <JSON from step 2>,
       permission_mode: "<mode>",
       parent_task_id: "<parent task id>"
     }
   })
   ```

   Supercritical runs use the row's effort (by default `xhigh` for Opus, `medium` for its fallbacks) or an effort the user named
   with `engine_state.py set-effort`, which also applies to sub-tasks that pass
   `parent_task_id`. `permission_mode` matters only for a config that opts into an `ask` row
   (pass the mode from the hook's supercritical line; missing counts as `default`): there a
   run without a recorded effort stops for a human unless auto mode inherits the parent's.

   If the Workflow tool is not available in this session, run the same steps inline
   instead, following the `cost-aware-orchestration` skill: run each step with
   `orchestrate.py step` (the `researcher` only when the decider flagged `needs_research`;
   only the Claude architect can also request it from its plan), launch the `scout`,
   `architect`, `implementer` and `reviewer` agents it returns with their model and effort,
   run the configured test command, and let the runner apply the exit-42 fallback and handoffs.
   Report that the run was inline.

   To resume after an interruption, relaunch with `resumeFromRunId`, or pass
   `handoff: ".claude/orchestrator/handoffs/<task-id>.md"` and the original `task_id`
   to continue from a saved handoff. A split plan that stopped at a task resumes there when
   relaunched with the same task and the original `task_id` (no new scout or architect call);
   one whose tasks are all done but whose review did not pass resumes at the review. In a
   resumed run's `tasks`, earlier runs' tasks appear as `{id, earlier_run: true}`, and
   `files_changed` lists every uncommitted change git sees.
5. Save the returned JSON as `.claude/orchestrator/results/<task_id>.md` (a short
   summary followed by the JSON in a fenced block).
6. Report the selected engine, model, effort, files changed, test results,
   review findings, and any fallback event. If `requires_human_review` is true, say so first;
   on a paused OpenRouter run (exit 43) show the run id and its resume/stop commands.
   The workflow stops and reports when tests stay red. For an unsplit `critical` task, do not ask yet: rerun it once
   as `supercritical`, inline, as step 11 of the `cost-aware-orchestration` skill says.
7. **Finishing after a pause (exit 43).** The workflow ends at the pause, so the code a
   resumed run writes is untested and unreviewed. If the user chooses to continue, do not
   relaunch the workflow with the original task (that redoes all of it). Instead:
   - Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/openrouter_run.py" --resume <run-id>` with
     Bash `run_in_background` and wait for its completion notice: a foreground call times
     out after 2 minutes and would stop the run. It may pause again (43): ask again.
   - After it exits 0, run the configured test command.
   - Route the review with `route_engine.py --role review --task-route <route> --task-id
     <task_id>` plus one `--implementation-model <model>` for every model that wrote code
     (the paused run's model and any earlier implementer or fix model), then dispatch that
     reviewer on the diff.
   - Last, unless `docs_sync.doc_updater` is `false` in the project config, run `--role docs` as in the `cost-aware-orchestration` skill.
