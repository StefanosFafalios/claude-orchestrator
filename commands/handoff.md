---
description: Save a handoff of the current task, or resume a saved one in a new session
argument-hint: save [task-id] | resume [task-id]
allowed-tools: Bash
disable-model-invocation: true
---

Arguments: `$ARGUMENTS`. `save` or nothing saves; `resume` resumes; anything else: show this usage and stop.
This works with Claude alone and needs no engine to be limited.

## Save

1. Do no more task work. Write the notes from this conversation, for a reader who has none of it. Leave out
   credentials and anything the code or the diff already shows.
2. Use the highest `route=<tier>` stated for the task being saved, never one stated for this command or other
   bookkeeping; with none stated, judge the task itself. For the id, use the task id already in
   use (progress and approvals are kept under it), else the user's, else a short one from the objective: letters,
   digits and dashes, at most 64. Run:

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/saved_handoff.py" save --task-id <id> --task-route <tier> <<'HANDOFF_NOTES'
   ## Objective
   What the user asked for, with their constraints.
   ## Completed work
   What is done and must not be redone.
   ## Decisions
   Each choice and why; alternatives rejected or tried without success; what the user approved or refused.
   ## Remaining work
   The next steps in order, and open questions.
   ## Relevant files
   - path/to/file
   ## Test output
   The latest result, and the command that gave it.
   HANDOFF_NOTES
   ```

   The last two sections are optional; write `none` in another one that has nothing. If the id exists, add
   `--replace` only when it is this same task; otherwise choose another id.
3. Show the path and any warning, then say: run `/clear`, then `/cost-aware-orchestrator:handoff resume <id>`.
   Do not commit the file.

## Resume

1. Without an id, run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/saved_handoff.py" list`. With one saved handoff, use it;
   with several, show them and ask which.
2. Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/saved_handoff.py" show <id>`. On an error, report it and stop.
3. Before any change, show the user the objective, the remaining work and the line that says whether the branch or
   working tree changed. If it says `CHANGED`, look at what changed (`git status`, `git log`), say how it affects the
   remaining work, and ask before continuing.
4. Continue only the remaining work, following its decisions and not redoing completed work. State
   `route=<saved tier>: resumed` and follow that tier's row with the same task id. Do not run the router again: the
   tier may rise, but never falls below the saved one. An approval in the notes covers only what it names.
