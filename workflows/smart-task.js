export const meta = {
  name: 'smart-task',
  description: 'Cost- and quota-aware classify, route, implement, test and review loop with Claude/Codex/OpenRouter fallback',
  whenToUse:
    'Invoked by /cost-aware-orchestrator:smart-task. Requires args {task, timestamp, plugin_root}; optional {classification, decider, task_id, handoff, permission_mode, parent_task_id}. Workflow scripts have no shell or clock, so the caller supplies the timestamp and plugin root.',
  phases: [
    { title: 'Classify', detail: 'cheap OpenRouter decider, else the keyword classifier' },
    { title: 'Route', detail: 'engine state, config and routing decisions' },
    { title: 'Scout', detail: 'cheap repository lookup for nontrivial tasks' },
    { title: 'Research', detail: 'web research for nontrivial tasks the decider flags as needing outside knowledge' },
    { title: 'Plan', detail: 'architect pass for complex, critical or supercritical tasks' },
    { title: 'Implement', detail: 'routed engine implements' },
    { title: 'Test', detail: 'configured project test command' },
    { title: 'Fix', detail: 'failing tests: one fix pass, then one escalation' },
    { title: 'Review', detail: 'independent review, preferably on the other engine' },
    { title: 'Fallback', detail: 'usage limit: mark engine, write handoff, switch' },
    { title: 'Finalize', detail: 'record results in engine state' },
    { title: 'Docs', detail: 'update AI instruction docs after tests and review pass' },
  ],
}

// `args` may arrive as a JSON string depending on the invoking runtime.
const ARGS = typeof args === 'string' ? (() => { try { return JSON.parse(args) } catch (e) { return { task: args } } })() : (args || {})

const ROUTES = ['trivial', 'standard', 'complex', 'critical', 'supercritical']
const PLANNED = ['complex', 'critical', 'supercritical']
const PLUGIN = 'cost-aware-orchestrator'
const TASK = String(ARGS.task || '').trim()
const ROOT = String(ARGS.plugin_root || '')
if (!TASK) throw new Error('smart-task requires args.task')
// The plugin root is interpolated into shell commands: allow only a plain absolute path.
if (!/^\/[A-Za-z0-9._\/ -]+$/.test(ROOT)) throw new Error(`smart-task requires a plain absolute args.plugin_root, got ${JSON.stringify(ROOT)}`)

const SCRIPTS = `${ROOT}/scripts`
const q = s => `'${String(s).replace(/'/g, `'\\''`)}'`
const PY = name => `python3 ${q(`${SCRIPTS}/${name}`)}`

function fnv1a(text) {
  let h = 0x811c9dc5
  for (const ch of text) { h ^= ch.codePointAt(0); h = Math.imul(h, 0x01000193) >>> 0 }
  return h.toString(16).padStart(8, '0')
}

// At most 64 characters, so engine_state.py set-effort accepts every task id.
const SAFE_ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/
const slug = TASK.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+/, '').slice(0, 32).replace(/-+$/, '') || 'task'
const TASK_ID = SAFE_ID.test(String(ARGS.task_id || '')) ? ARGS.task_id : `${slug}-${fnv1a(`${TASK}|${ARGS.timestamp || 'no-timestamp'}`)}`
const RUN = `.claude/orchestrator/runs/${TASK_ID}`
const PARENT = String(ARGS.parent_task_id || '')
if (PARENT && !/^[A-Za-z0-9._-]{1,64}$/.test(PARENT)) throw new Error(`invalid args.parent_task_id: ${JSON.stringify(PARENT)}`)
// Newline-joined so heredoc delimiters stay alone on their lines; any failure aborts.
const script = lines => ['set -e', ...lines].join('\n')

// Write text to a file without any shell interpretation of its contents.
function heredoc(path, text) {
  const delim = `ORCH_${fnv1a(text)}_EOF`
  if (text.split('\n').includes(delim)) throw new Error('text collides with heredoc delimiter')
  return `cat > ${q(path)} <<'${delim}'\n${text}\n${delim}`
}

// ---------------------------------------------------------------------------
// bash(): workflow scripts cannot spawn processes, so a minimal Haiku agent runs
// each command verbatim and returns its exit code and output.
// ponytail: one cheap agent per command; a native workflow shell would remove this hop.
const BASH_SCHEMA = {
  type: 'object',
  required: ['exit_code', 'stdout', 'stderr'],
  properties: {
    exit_code: { type: 'number' },
    stdout: { type: 'string', description: 'verbatim, last 6000 characters at most' },
    stderr: { type: 'string', description: 'verbatim, last 2000 characters at most' },
  },
}

async function bash(command, label, phaseName, timeoutMs = 120000) {
  const r = await agent(
    `Run exactly this command once with the Bash tool (timeout ${timeoutMs} ms) from the project root.
Do not change it, do not run anything else, do not interpret or fix anything.
Report the exit code, stdout and stderr verbatim.

<command>
${command}
</command>`,
    { label, phase: phaseName, schema: BASH_SCHEMA, model: 'haiku', effort: 'low' },
  )
  if (!r) throw new Error(`bash helper failed to run ${label}`)
  return r
}

function parseJson(text, label) {
  const start = text.indexOf('{'), end = text.lastIndexOf('}')
  try { return JSON.parse(text.slice(start, end + 1)) } catch (e) { throw new Error(`${label}: unparseable JSON output`) }
}

function sections(stdout) {
  const parts = stdout.split(/^===([A-Z_]+)===\s*$/m)
  const out = {}
  for (let i = 1; i < parts.length; i += 2) out[parts[i]] = parts[i + 1].trim()
  return out
}

// ---------------------------------------------------------------------------
// Schemas for agent results.
const SCOUT_SCHEMA = {
  type: 'object',
  required: ['files', 'impact'],
  properties: {
    files: { type: 'array', items: { type: 'string' } },
    symbols: { type: 'array', items: { type: 'string' } },
    impact: { type: 'string' },
    route: { type: 'string', enum: ROUTES },
    route_reason: { type: 'string' },
  },
}
const PLAN_SCHEMA = {
  type: 'object',
  required: ['assessment', 'steps', 'risks', 'test_strategy'],
  properties: {
    assessment: { type: 'string' },
    steps: { type: 'array', items: { type: 'string' } },
    risks: { type: 'array', items: { type: 'string' } },
    test_strategy: { type: 'string' },
    rollback: { type: 'string' },
    research_query: { type: 'string', description: 'a generic question (no code, paths or project names), only if outside knowledge is still needed' },
    tasks: {
      type: 'array',
      description: 'only when splitting is clearly cheaper: at most 8 parts, each leaving the tests passing, in dependency order',
      items: {
        type: 'object',
        required: ['id', 'goal', 'tier'],
        properties: {
          id: { type: 'string', description: 't1, t2, ...' },
          goal: { type: 'string' },
          tier: { type: 'string', enum: ['standard', 'complex', 'critical'] },
          type: { type: 'string' },
          files: { type: 'array', items: { type: 'string' } },
          depends_on: { type: 'array', items: { type: 'string' } },
          acceptance: { type: 'string' },
        },
      },
    },
  },
}
const RESEARCH_SCHEMA = {
  type: 'object',
  required: ['report'],
  properties: { report: { type: 'string', description: 'findings, then each source URL with its date, then open uncertainties' } },
}
const IMPL_SCHEMA = {
  type: 'object',
  required: ['status', 'summary', 'files_changed', 'completed_work', 'remaining_work', 'usage_limited'],
  properties: {
    status: { type: 'string', enum: ['done', 'partial', 'blocked'] },
    summary: { type: 'string' },
    files_changed: { type: 'array', items: { type: 'string' } },
    completed_work: { type: 'string' },
    remaining_work: { type: 'string', description: 'empty when done' },
    tests_run: { type: 'array', items: { type: 'string' } },
    risks: { type: 'array', items: { type: 'string' } },
    reroute: { type: 'string', enum: ['up', 'down'] },
    reroute_reason: { type: 'string' },
    usage_limited: { type: 'boolean', description: 'true only if a usage/quota limit message stopped the work' },
  },
}
const FINDINGS_SCHEMA = {
  type: 'object',
  required: ['findings'],
  properties: {
    findings: {
      type: 'array',
      items: {
        type: 'object',
        required: ['severity', 'title'],
        properties: {
          severity: { type: 'string', enum: ['blocker', 'high', 'medium', 'low'] },
          category: { type: 'string', enum: ['correctness', 'efficiency', 'best-practice', 'security', 'standards', 'reduction'] },
          title: { type: 'string' },
          file: { type: 'string' },
          detail: { type: 'string' },
        },
      },
    },
  },
}

const DOCS_SCHEMA = {
  type: 'object',
  required: ['changed', 'files'],
  properties: {
    changed: { type: 'boolean' },
    files: { type: 'array', items: { type: 'string' } },
    verified: { type: 'array', items: { type: 'string' } },
    user_docs: { type: 'array', items: { type: 'string' } },
    reason: { type: 'string' },
  },
}
// The body of agents/doc-updater.md up to its ## Reporting block, verbatim (a test checks it): Codex and OpenRouter get it in the prompt.
const DOC_RULES = `Check whether the finished task changed behavior, commands, paths, conventions or workflows that the project's AI instruction docs describe. If it did, make the smallest accurate edit; otherwise edit nothing and report \`no change\`.

Scope (edit only these):
- \`docs/AI_CONTEXT.md\` and any nested \`AI_CONTEXT.md\`, \`CLAUDE.md\`, \`AGENTS.md\`
- \`docs/agents/**/*.md\`
- \`.claude/skills/**/SKILL.md\` and \`.claude/agents/*.md\`
- when the project is the cost-aware-orchestrator plugin itself (\`.claude-plugin/plugin.json\`), also its \`skills/\`, \`agents/\` and \`commands/\` docs

When the brief names a docs-sync report (JSON from \`docs_check.py report\`), start from it. For each \`docs_to_review\` entry, update what the change made stale in that doc, or count the doc as verified unchanged. Correct each \`dead_paths\` entry in a doc within the scope to the file's new location; if the file was deleted, say so in \`reason\`; a dead path in any other doc goes to \`user_docs\`. A listed doc outside the scope (README and other user-facing docs) is never edited: list it in \`user_docs\`.

Rules:
- When \`CLAUDE.md\` or \`AGENTS.md\` only points to a shared \`AI_CONTEXT.md\` (the \`sync_instructions.py\` layout), edit the shared file; never turn a pointer back into a copy.
- Never edit user-facing docs (README, CHANGELOG, files under \`docs/\` other than \`docs/agents/**\`), code, tests or config.
- Describe only what the diff shows; never invent behavior.
- Use Bash only to read: \`git diff\`, \`git log\`, \`git status\`.
- Never commit.

Return JSON: \`{"changed": true|false, "files": [edited paths], "verified": [docs checked and left unchanged], "user_docs": [user-facing docs that may need a human], "reason": "one line"}\`.`
// The scope above as paths. ponytail: plugin skill/agent/command docs count in any project (the workflow
// cannot see whether the project is the plugin); check .claude-plugin/plugin.json if that matters.
const DOC_SCOPE = /(^|\/)(AI_CONTEXT|CLAUDE|AGENTS)\.md$|^docs\/agents\/.+\.md$|^\.claude\/(skills\/.+\/SKILL|agents\/[^/]+)\.md$|^(skills|agents|commands)\/.+\.md$/

// ---------------------------------------------------------------------------
phase('Classify')
let classification = ARGS.classification
if (!classification || !ROUTES.includes(classification.route)) {
  const taskFile = q(`${RUN}/task.txt`)
  const keywords = `${PY('classify_task.py')} --task-file ${taskFile}`
  // The cheap decider never blocks: its exit 3 (or any failure) falls back to the keyword classifier.
  const classify = ARGS.decider === false ? keywords : `${PY('decide_route.py')} < ${taskFile} || ${keywords}`
  const r = await bash(script([`mkdir -p ${q(RUN)}`, heredoc(`${RUN}/task.txt`, TASK), classify]), 'classify', 'Classify')
  if (r.exit_code !== 0) throw new Error(`classification exited ${r.exit_code}: ${r.stderr.slice(-500)}`)
  classification = parseJson(r.stdout, 'classification')
}
let ROUTE = classification.route
if (classification.ask === true && ROUTES.includes(classification.alternative)) {
  // The workflow cannot ask the user: take the higher tier.
  ROUTE = ROUTES[Math.max(ROUTES.indexOf(ROUTE), ROUTES.indexOf(classification.alternative))]
  log(`decider unsure (${classification.confidence}): took ${ROUTE}`)
}
log(`${TASK_ID}: ${ROUTE} (${classification.reason})`)

// The workflow never asks questions, so every route is headless; for opt-in `ask` rows, auto mode lets the router inherit a parent's effort.
const TYPE = String(classification.type || '')
const ROUTE_FLAGS = ` --task-id ${q(TASK_ID)} --headless --permission-mode ${q(ARGS.permission_mode || 'default')}` +
  (PARENT ? ` --parent-task-id ${q(PARENT)}` : '') + (TYPE ? ` --task-type ${q(TYPE)}` : '')

// A job is what one implementation routes under. MAIN follows reroutes; a split task has its own tier and sub-task id,
// with the workflow's task as its parent (OpenRouter approvals and supercritical effort are looked up there).
const MAIN = { get route() { return ROUTE }, taskId: TASK_ID, flags: ROUTE_FLAGS }
function taskJob(t) {
  const taskId = `${TASK_ID}.${t.id}`
  const type = t.type || TYPE
  return { id: t.id, route: t.tier, taskId, brief: t.brief,
    flags: ` --task-id ${q(taskId)} --headless --permission-mode ${q(ARGS.permission_mode || 'default')} --parent-task-id ${q(TASK_ID)}` +
      (PARENT ? ` --parent-task-id ${q(PARENT)}` : '') + (type ? ` --task-type ${q(type)}` : '') }
}

phase('Route')
const routeCmd = (role, extra = '', job = MAIN) => `${PY('route_engine.py')} --role ${role} --task-route ${job.route}${job.flags}${extra}`

// implModels ['auto'] lets the router derive the implementer; otherwise it lists every model that wrote code,
// so review picks a model that is none of them and at least as capable as the strongest.
const implFlags = models => models.map(m => ` --implementation-model ${q(m)}`).join('')
async function routeAll(phaseName, implModels = ['auto']) {
  const r = await bash(
    script([
      `mkdir -p ${q(RUN)}`,
      heredoc(`${RUN}/task.txt`, TASK),
      `echo ===STATE===`, `${PY('engine_state.py')} status`,
      `echo ===CONFIG===`, `${PY('engine_state.py')} config`,
      `echo ===IMPLEMENTATION===`, routeCmd('implementation'),
      `echo ===SCOUT===`, routeCmd('scout'),
      `echo ===ARCHITECTURE===`, routeCmd('architecture'),
      `echo ===REVIEW===`, routeCmd('review', implFlags(implModels)),
      `echo ===STYLE_REVIEW===`, routeCmd('style_review'),
    ]),
    'route', phaseName,
  )
  if (r.exit_code !== 0) throw new Error(`routing failed (exit ${r.exit_code}); invalid config stops orchestration: ${r.stderr.slice(-500)}`)
  const s = sections(r.stdout)
  const out = {}
  for (const key of ['STATE', 'CONFIG', 'IMPLEMENTATION', 'SCOUT', 'ARCHITECTURE', 'REVIEW', 'STYLE_REVIEW']) out[key] = parseJson(s[key] || '', key)
  return out
}

// One role, never on the excluded engines (each already hit its limit).
async function routeRole(role, exclude, phaseName, extra = '', job = MAIN) {
  const r = await bash(routeCmd(role, `${exclude.map(e => ` --exclude-engine ${q(e)}`).join('')}${extra}`, job), `route:${role}`, phaseName)
  if (r.exit_code !== 0) throw new Error(`routing failed (exit ${r.exit_code}): ${r.stderr.slice(-500)}`)
  return parseJson(r.stdout, `route:${role}`)
}

let routing = await routeAll('Route')
const CONFIG = routing.CONFIG
let impl = routing.IMPLEMENTATION
log(`implementation → ${impl.engine} ${impl.model} ${impl.effort}: ${impl.reason}`)

const fallbackEvents = []
const rerouteEvents = []
const handoffs = []
const taskResults = []  // split plans: one {id, tier, engine, model, tests} per finished task
const writers = new Set()  // every model that wrote code; none of them may review it
let requiresHumanReview = Boolean(impl.requires_human_review)

// Stop the workflow for a human.
function stop(summary, filesChanged = []) {
  return {
    task_id: TASK_ID, route: ROUTE,
    implementation_engine: 'none', implementation_model: '', implementation_effort: '',
    review_engine: 'none', review_findings: [], files_changed: filesChanged, tests: { skipped: true },
    docs: { engine: 'none', changed: false, files: [] },
    fallback_events: fallbackEvents, reroute_events: rerouteEvents, requires_human_review: true, summary, handoffs,
    tasks: taskResults, writers: [...writers],
  }
}
const noEngine = (filesChanged = []) =>
  stop(`No engine available: ${impl.reason}. Wait for a quota reset or approve manual work.`, filesChanged)

async function reroute(source, to, reason) {
  const down = ROUTES.indexOf(to) < ROUTES.indexOf(ROUTE)
  if (rerouteEvents.length || !ROUTES.includes(to) || to === ROUTE || (down && ROUTES.indexOf(ROUTE) >= ROUTES.indexOf('critical'))) {
    log(`reroute ignored: ${source} ${ROUTE} → ${to} (${reason || 'no reason'})`)
    return false
  }
  const from = ROUTE
  ROUTE = to
  routing = await routeAll(source === 'scout' ? 'Scout' : 'Implement')
  impl = routing.IMPLEMENTATION
  requiresHumanReview ||= Boolean(impl.requires_human_review)
  rerouteEvents.push({ source, from, to, reason: reason || '' })
  log(`reroute: ${source} ${from} → ${to} (${reason || 'no reason'})`)
  return true
}

if (impl.engine === 'none') return noEngine()

// ---------------------------------------------------------------------------
// Codex and OpenRouter steps run through orchestrate.py: one bash() call routes the step, runs the
// wrapper, falls back on a usage limit (42) or an unavailable engine (44), and returns compact JSON.
// Exit 43 (an OpenRouter run paused over its budget) comes back as status "paused", never retried.
const ENGINES = ['claude', 'codex', 'openrouter']
const NAMES = { codex: 'Codex', openrouter: 'OpenRouter' }
const pausedSummary = s =>
  `OpenRouter paused over its ${s.window ? `${s.window} ` : ''}budget: run openrouter_run.py --resume ${s.run_id} or --stop ${s.run_id}.`

// o: {job, brief, briefFile, handoff, completed, remaining, query, files, exclude, implModels, limited, styleSkipped, eventPhase}
async function runStep(role, phaseName, o = {}) {
  const job = o.job || MAIN
  const dir = `${RUN}/step-input`
  const lines = [`mkdir -p ${q(dir)}`]
  let flags = o.briefFile && !o.handoff ? ` --brief @${q(o.briefFile)}` : ''
  const texts = { brief: o.handoff || o.briefFile ? undefined : o.brief, completed: o.completed, remaining: o.remaining, query: o.query }
  for (const [key, text] of Object.entries(texts)) {
    if (text === undefined || text === null) continue
    const file = `${dir}/${role}-${key}.txt`
    lines.push(heredoc(file, String(text)))
    flags += ` --${key} @${q(file)}`
  }
  if (o.handoff) flags += ` --handoff ${q(o.handoff)}`
  for (const f of o.files || []) flags += ` --relevant-file ${q(f)}`
  for (const e of o.exclude || []) flags += ` --exclude-engine ${q(e)}`
  for (const m of o.implModels || []) flags += ` --implementation-model ${q(m)}`
  if (o.limited) flags += ` --limited-engine ${q(o.limited)}`
  if (o.styleSkipped) flags += ' --style-skipped'
  if (role === 'implementation') flags += ' --no-tests'  // the workflow runs its own test-and-fix ladder
  lines.push(`${PY('orchestrate.py')} step --role ${role} --task-route ${job.route}${job.flags}${flags}`)
  const r = await bash(script(lines), `step:${role}`, phaseName, 600000)
  if (r.exit_code !== 0) {
    const error = `orchestrate.py step exited ${r.exit_code}: ${r.stderr.slice(-500)}`
    // Only implementation aborts: a later step failing must leave the changed work for a human, not lose it.
    if (role === 'implementation') throw new Error(error)
    log(error)
    return { status: 'failed', engine: 'none', model: '', effort: '', error, fallback_events: [] }
  }
  const s = parseJson(r.stdout, `step:${role}`)
  for (const e of s.fallback_events || []) {
    fallbackEvents.push({ phase: o.eventPhase || role, ...e, ...(role === 'implementation' && s.handoff ? { handoff: s.handoff } : {}) })
  }
  if (role === 'implementation' && s.handoff) handoffs.push(s.handoff)
  requiresHumanReview ||= Boolean(s.requires_human_review)
  log(`${role} → ${s.status} on ${s.engine} ${s.model || ''}`)
  return s
}

// A Codex/OpenRouter implementation result in the shape runClaude returns.
function asRun(s) {
  const files = s.files_changed || []
  if (s.status === 'paused') return { paused: true, limited: false, ok: false, summary: pausedSummary(s), files_changed: files, completed_work: '', remaining_work: TASK }
  if (s.status === 'blocked') return { limited: true, ok: false, summary: `No engine left: ${s.reason}`, files_changed: files, completed_work: '', remaining_work: TASK }
  if (s.status === 'done') return { limited: false, ok: true, summary: (s.answer || '').slice(-1500), files_changed: files, completed_work: `${NAMES[s.engine]} implementation run`, remaining_work: '' }
  return { limited: false, ok: false, summary: `${NAMES[s.engine] || s.engine} failed (ordinary error, not handed off): ${(s.error || '').slice(-800)}`,
    files_changed: files, completed_work: '', remaining_work: TASK }
}

async function writeHandoff(source, target, completed, remaining, files, phaseName, testOutput = '', job = MAIN) {
  const maxFiles = (CONFIG.codex || {}).max_files_per_fallback || 5
  const fileArgs = files.slice(0, target === 'claude' ? files.length : maxFiles).map(f => ` --relevant-file ${q(f)}`).join('')
  const r = await bash(
    script([
      `mkdir -p ${q(RUN)}`,
      heredoc(`${RUN}/task.txt`, TASK),
      heredoc(`${RUN}/completed.txt`, completed),
      heredoc(`${RUN}/remaining.txt`, remaining),
      heredoc(`${RUN}/test-output.txt`, testOutput),
      `${PY('write_handoff.py')} --task-id ${q(job.taskId)} --objective @${q(job.brief || `${RUN}/task.txt`)} --task-route ${job.route}` +
        ` --source-engine ${q(source)} --target-engine ${target}` +
        ` --completed-work @${q(`${RUN}/completed.txt`)} --remaining-work @${q(`${RUN}/remaining.txt`)}` +
        ` --test-output @${q(`${RUN}/test-output.txt`)}${fileArgs}`,
    ]),
    `handoff:${target}`, phaseName,
  )
  if (r.exit_code !== 0) throw new Error(`write_handoff.py exited ${r.exit_code}: ${r.stderr.slice(-500)}`)
  const path = r.stdout.trim().split('\n').pop()
  handoffs.push(path)
  return path
}

let scoutFiles = []
let context = ''
let planned = false
let researched = false
let researchSaved = false  // research.md holds this run's report (an earlier run with the task id may have left one)
let SPLIT = null  // orchestrate.py plan's result when the architect's task list splits

// Store the architect's reply (in `file`, written by `lines`) as a task list; anything but a split keeps one implementation.
// The briefs' objective is the task plus this run's research report, joined on disk (never resent through bash()).
async function splitPlan(file, lines = []) {
  const [task, research, objective] = ['task.txt', 'research.md', 'objective.txt'].map(f => q(`${RUN}/${f}`))
  const r = await bash(script([
    `mkdir -p ${q(RUN)}`, ...lines,
    `{ cat ${task};${researchSaved ? ` echo; echo; cat ${research};` : ''} } > ${objective}`,
    `${PY('orchestrate.py')} plan --task-id ${q(TASK_ID)} --task-route ${ROUTE} --plan @${q(file)} --objective @${objective}`,
  ]), 'plan:split', 'Plan')
  if (r.exit_code !== 0) { log(`no split: orchestrate.py plan exited ${r.exit_code}`); return }
  const out = parseJson(r.stdout, 'plan:split')
  if (out.status !== 'split') { log(`no split: ${out.reason}`); return }
  SPLIT = out
  log(`split: ${out.tasks.map(t => `${t.id} ${t.tier}`).join(', ')}${out.notes.length ? ` (${out.notes.join('; ')})` : ''}`)
}
// A rerun with the same task id resumes an unfinished split plan instead of planning again, at the plan's route
// or higher (a rerun classified lower never lowers the final review). A plan whose tasks are all done but whose
// review never passed resumes at the review.
async function resumeSplit() {
  const r = await bash(`${PY('orchestrate.py')} plan --task-id ${q(TASK_ID)} --next`, 'plan:resume', 'Plan')
  const out = r.exit_code === 0 ? parseJson(r.stdout, 'plan:resume') : {}
  const atReview = out.status === 'complete' && !out.reviewed
  if (out.status !== 'next' && !atReview) return false
  const route = atReview && ROUTES.indexOf(out.top_tier) > ROUTES.indexOf(out.route) ? out.top_tier : out.route
  if (ROUTES.indexOf(route) > ROUTES.indexOf(ROUTE)) ROUTE = route
  if (atReview) for (const m of out.implementation_models) writers.add(m)
  SPLIT = { tasks: [], notes: [], next: atReview ? null : out.task }
  for (const id of out.done) taskResults.push({ id, earlier_run: true })
  log(atReview ? 'resuming the split plan at its review (every task is done)'
    : `resuming the split plan at ${out.task.id} (done: ${out.done.join(', ') || 'none'})`)
  return true
}
const claudeSplit = p => Array.isArray(p.tasks) && p.tasks.length > 1
  ? splitPlan(`${RUN}/architect.json`, [heredoc(`${RUN}/architect.json`, JSON.stringify({ tasks: p.tasks }))]) : null

// Architect plan for complex and harder work; appends to `context`, runs at most once. With `split` (the first
// plan only, never one made mid-implementation) a task list in the reply may split the work.
// Returns a stop result when a human must act first, otherwise null.
async function plan(split = false) {
  if (!PLANNED.includes(ROUTE)) return null
  const ar = routing.ARCHITECTURE
  // A supercritical `ask` row, headless outside auto mode: nobody chose the effort, so no architect call.
  // (An unavailable architecture engine also has no effort; that only skips the plan.)
  if (ar.engine !== 'none' && ar.requires_human_review && !ar.effort) {
    // The generated task id hashes the timestamp, so the rerun must reuse it to find the recorded effort.
    return stop(`Supercritical effort needs a human: ${ar.reason}. Record it with ` +
      `engine_state.py set-effort --task-id ${TASK_ID} --effort <level>, then rerun with task_id: ${TASK_ID}.`)
  }
  if (planned || ARGS.handoff) return null
  planned = true
  phase('Plan')
  const prompt = `Task (${ROUTE}): ${TASK}${context}\n\nAssess and return a minimal implementation plan.`
  if (ar.engine === 'claude') {
    const p = await agent(prompt, {
      agentType: `${PLUGIN}:architect`, label: 'plan', phase: 'Plan', schema: PLAN_SCHEMA, model: ar.model, effort: ar.effort,
    })
    if (p) {
      if (p.research_query && !researched) await researchPass(p.research_query)
      context += `\n\nArchitect plan:\n${p.steps.map((s, i) => `${i + 1}. ${s}`).join('\n')}\nRisks: ${p.risks.join('; ')}\nTest strategy: ${p.test_strategy}`
      if (p.rollback) context += `\nRollback: ${p.rollback}`
      if (split) await claudeSplit(p)
    }
  } else if (ar.engine !== 'none') {
    const s = await runStep('architecture', 'Plan', { brief: prompt })
    if (s.status === 'paused') return stop(pausedSummary(s))
    if (s.status === 'done') {
      context += `\n\nArchitect plan (${s.model}):\n${s.answer}`
      if (split) await splitPlan(`${s.log_dir}/answer.md`)
    } else if (s.status === 'agent') {
      const p = await agent(prompt, { agentType: `${PLUGIN}:architect`, label: 'plan', phase: 'Plan', schema: PLAN_SCHEMA, model: s.model, effort: s.effort })
      if (p) context += `\n\nArchitect plan:\n${p.steps.map((x, i) => `${i + 1}. ${x}`).join('\n')}\nRisks: ${p.risks.join('; ')}\nTest strategy: ${p.test_strategy}`
      if (p && split) await claudeSplit(p)
    } else log(`plan ${s.status} (${s.engine}): continuing without a plan`)
  } else {
    log(`plan skipped: ${ar.reason}`)
  }
  return null
}

// Scout on the routed engine: Claude's scout agent, or the engine's wrapper read-only. A constrained
// pick (one atomic task, human review) is not worth the quota. Returns a stop result or null.
async function scoutPass() {
  const prompt = `Task (${ROUTE}): ${TASK}\n\nFind the files and symbols this task touches and summarize the impact.`
  const sr = routing.SCOUT
  if (sr.engine === 'none' || sr.scope === 'single_atomic_task' || sr.requires_human_review) {
    log(`scout skipped: ${sr.engine === 'none' ? sr.reason : `${sr.engine} is constrained`}`)
    return null
  }
  let tier = sr
  if (sr.engine !== 'claude') {
    const s = await runStep('scout', 'Scout', { brief: `${prompt}\nDo not modify files.` })
    if (s.status === 'paused') return stop(pausedSummary(s))
    if (s.status === 'done') context += `\n\nScout findings (${s.model}):\n${s.answer}`
    if (s.status !== 'agent') {
      if (s.status !== 'done') log(`scout ${s.status} (${s.engine}); continuing without it`)
      return null
    }
    tier = s  // fell back to Claude
  }
  const scout = await agent(prompt, {
    agentType: `${PLUGIN}:scout`, label: 'scout', phase: 'Scout', schema: SCOUT_SCHEMA, model: tier.model, effort: tier.effort,
  })
  if (scout) {
    scoutFiles = scout.files || []
    context += `\n\nScout findings:\nFiles: ${scoutFiles.join(', ')}\nSymbols: ${(scout.symbols || []).join(', ')}\nImpact: ${scout.impact}`
    if (scout.route) await reroute('scout', scout.route, scout.route_reason)
  }
  return null
}

// Web research on the routed engine; appends the report to `context`. The query is a generic question: OpenRouter
// never sees the task text, so without a query it is excluded. A failed or skipped step never blocks the task.
async function researchPass(query) {
  phase('Research')
  const prompt = `Task (${ROUTE}): ${TASK}\n${query ? `Research question: ${query}\n` : ''}\nFind the outside knowledge this task needs (current docs, API facts, recent changes) ` +
    `and return a short sourced report. Search only with generic queries: never include code, paths, project names or secrets.`
  const rr = await routeRole('research', query ? [] : ['openrouter'], 'Research')
  if (rr.engine === 'none' || rr.scope === 'single_atomic_task' || rr.requires_human_review) {
    log(`research skipped: ${rr.engine === 'none' ? rr.reason : `${rr.engine} is constrained`}`)
    return
  }
  researched = true  // only a step that reached an engine uses up the one research pass
  let tier = rr, report = ''
  if (rr.engine !== 'claude') {
    const s = await runStep('research', 'Research', { brief: TASK, query: query || undefined })
    if (s.status === 'done') report = s.answer
    else if (s.status === 'agent') tier = s
    else { log(`research ${s.status} (${s.engine}); continuing without it`); return }
  }
  if (!report) {
    const r = await agent(prompt, {
      agentType: `${PLUGIN}:researcher`, label: 'research', phase: 'Research', schema: RESEARCH_SCHEMA, model: tier.model, effort: tier.effort,
    })
    report = r ? r.report : ''
  }
  if (!report) { log(`research failed (${tier.engine}); continuing without it`); return }
  const section = `Research report (${tier.model}):\n${report}`
  context += `\n\n${section}`
  const saved = await bash(script([`mkdir -p ${q(RUN)}`, heredoc(`${RUN}/research.md`, section)]), 'research:save', 'Research')
  researchSaved = saved.exit_code === 0
}

// A rerun of a stopped split plan (same task id) goes straight to its pending task: its briefs already hold the context.
const resumed = !ARGS.handoff && SAFE_ID.test(String(ARGS.task_id || '')) && await resumeSplit()
// A resumed handoff already carries its context: no scout or plan.
if (!resumed && ROUTE !== 'trivial' && !ARGS.handoff) {
  phase('Scout')
  const scoutStop = await scoutPass()
  if (scoutStop) return scoutStop
}
if (impl.engine === 'none') return noEngine()
if (!resumed && ROUTE !== 'trivial' && !ARGS.handoff && classification.needs_research === true) {
  await researchPass(typeof classification.research_query === 'string' ? classification.research_query.trim() : '')
}
const planStop = resumed ? null : await plan(true)
if (planStop) return planStop

async function runClaude(tier, handoffPath, prompt = null) {
  let brief
  if (prompt) {
    brief = prompt  // a split task: the runner's prompt points at its copy of the task brief (or a handoff)
  } else if (handoffPath) {
    brief = `Read the orchestration handoff at ${handoffPath}. Complete only its "Remaining work". ` +
      `Do not redo anything listed under "Do not redo". Follow its constraints and output contract.`
  } else {
    const scope = impl.scope === 'single_atomic_task'
      ? '\n\nQuota is constrained: complete only the first atomic step and list everything else under remaining_work.'
      : ''
    brief = `Task (${ROUTE}): ${TASK}${context}${scope}`
  }
  phase('Implement')
  const r = await agent(brief, {
    agentType: `${PLUGIN}:implementer`, label: 'implement:claude', phase: 'Implement', schema: IMPL_SCHEMA,
    model: tier.model, effort: tier.effort,
  })
  if (!r) return { limited: false, ok: false, summary: 'Claude implementer failed (ordinary error, not handed off)', files_changed: [], completed_work: '', remaining_work: TASK }
  return { limited: Boolean(r.usage_limited), ok: r.status === 'done', ...r }
}

// ---------------------------------------------------------------------------
const enginesUsed = new Set()
const testCommand = ((CONFIG.commands || {}).test || '').trim()
const fixEvents = []

async function runTests(label, phaseName) {
  const t = await bash(
    `mkdir -p ${q(RUN)}; ( ${testCommand} ) > ${q(`${RUN}/test.out`)} 2>&1; code=$?; tail -c 4000 ${q(`${RUN}/test.out`)}; exit $code`,
    label, phaseName, 600000,
  )
  return { command: testCommand, skipped: false, exit_code: t.exit_code, passed: t.exit_code === 0, output_tail: t.stdout.slice(-2000) }
}

// Escalation after a failed fix pass: another engine at the job's route, else (unsplit work only) the architecture
// model when it differs from the implementer. At supercritical that model never implements, so it stays free to review.
async function escalation(job, engine, tier) {
  const limited = fallbackEvents.map(e => e.from)
  const other = await routeRole('implementation', [engine, ...limited], 'Fix', '', job)
  if (other.engine !== 'none') return { engine: other.engine, tier: { model: other.model, effort: other.effort }, why: 'escalation to another engine' }
  const top = routing.ARCHITECTURE
  if (job === MAIN && ROUTE !== 'supercritical' && top.engine !== 'none' && top.effort && top.model !== tier.model && !limited.includes(top.engine)) {
    return { engine: top.engine, tier: { model: top.model, effort: top.effort }, why: 'escalation to the architecture model' }
  }
  return null
}

// One implementation with fallback across engines (at most one attempt per engine), then the tests and the bounded
// fix ladder. `first` ({engine, tier, handoff}) starts unsplit work on the routed engine; a split task (`first` null)
// starts with the runner, which routes it at the task's tier. A task never reroutes: a reroute request, a block,
// a pause, a failure or red tests stop the run. Returns {result, tests, engine, tier, models} or {stopped}.
async function implement(job, first) {
  const task = job !== MAIN
  const halt = async (why, files = []) => {
    // A stopped task stays pending; its writers are recorded now so they never review it after a rerun.
    if (task && own.size) {
      await bash(`${PY('orchestrate.py')} plan --task-id ${q(TASK_ID)} --next${[...own].map(m => ` --model ${q(m)}`).join('')}`, 'plan:writers', 'Implement')
    }
    return { stopped: stop(task ? taskStopSummary(job, why) : why, files) }
  }
  const tried = new Set()
  const own = new Set()  // the models that wrote this job's code
  const wrote = m => { if (m) { writers.add(m); own.add(m) } }
  let engine = first ? first.engine : 'runner'
  let tier = first ? first.tier : null
  let handoffPath = first ? first.handoff : null
  let prompt = null
  let result = null
  while (true) {
    let s, claudeOut = null
    if (engine === 'claude') {
      enginesUsed.add(engine)
      wrote(tier.model)
      const out = await runClaude(tier, handoffPath, prompt)
      if (!out.limited && !out.ok && out.reroute) {
        if (task) return halt(`the implementer asked to reroute ${out.reroute} (${out.reroute_reason || 'no reason'})`, out.files_changed || [])
        const index = ROUTES.indexOf(ROUTE) + (out.reroute === 'up' ? 1 : out.reroute === 'down' ? -1 : 99)
        if (await reroute('implementer', ROUTES[index], out.reroute_reason)) {
          if (impl.engine === 'none') return { stopped: noEngine(out.files_changed || []) }
          const before = context
          const planHalt = await plan()  // an upgrade into a planned route gets its plan now (never split)
          if (planHalt) return { stopped: planHalt }
          handoffPath = await writeHandoff(engine, impl.engine, out.completed_work || '', `${out.remaining_work || TASK}${context.slice(before.length)}`,
            out.files_changed && out.files_changed.length ? out.files_changed : scoutFiles, 'Implement')
          engine = impl.engine
          tier = { model: impl.model, effort: impl.effort }
          continue
        }
      }
      if (!out.limited) { result = out; break }
      // Claude hit its limit: the runner marks it, writes the handoff and runs the rest elsewhere.
      phase('Fallback')
      tried.add('claude')
      claudeOut = out
      s = await runStep('implementation', 'Fallback', {
        job, limited: 'claude', ...(task ? { briefFile: job.brief } : { brief: TASK }), completed: out.completed_work || '',
        remaining: out.remaining_work || (task ? `the task in ${job.brief}` : TASK),
        exclude: [...tried], files: out.files_changed && out.files_changed.length ? out.files_changed : (task ? [] : scoutFiles),
      })
    } else {
      if (engine !== 'runner') { enginesUsed.add(engine); wrote(tier.model) }
      s = await runStep('implementation', 'Implement', task
        ? { job, briefFile: job.brief, handoff: handoffPath, exclude: [...tried] }
        : { brief: `${TASK}${context}`, handoff: handoffPath, exclude: [...tried], files: scoutFiles })
    }
    for (const e of s.fallback_events || []) { tried.add(e.from); enginesUsed.add(e.from); wrote(e.model) }
    if (s.status === 'agent') {  // a Claude route, or the runner fell back to Claude with a handoff
      engine = 'claude'
      tier = { model: s.model, effort: s.effort }
      handoffPath = s.handoff || handoffPath
      if (task) prompt = s.prompt
      continue
    }
    if (s.engine !== 'none') {
      engine = s.engine
      tier = { model: s.model, effort: s.effort }
      enginesUsed.add(engine)
      wrote(tier.model)
    }
    const run = asRun(s)
    if (run.paused || (task && s.status !== 'done')) return halt(run.summary, run.files_changed)
    result = s.status === 'blocked' && claudeOut ? claudeOut : run
    if (s.status === 'blocked') requiresHumanReview = true
    break
  }
  if (task && !result.ok) return halt(result.summary || 'the implementer did not finish', result.files_changed || [])

  phase('Test')
  let tests = { command: testCommand || null, skipped: true }
  if (testCommand && result.ok !== false) {
    tests = await runTests('test', 'Test')
    // Quality ladder, bounded: one fix pass on the same engine, then one escalation.
    for (const pass of ['fix', 'escalation']) {
      if (tests.passed) break
      const a = pass === 'fix' ? { engine, tier, why: 'fix pass on the same engine' } : await escalation(job, engine, tier)
      if (!a) break
      phase('Fix')
      log(`tests failed (exit ${tests.exit_code}): ${a.why} (${a.engine} ${a.tier.model})`)
      const hp = await writeHandoff(engine, a.engine, 'The implementation is in the current diff; the project tests fail.',
        'Make the failing tests pass with the smallest change. Do not rewrite or broaden the implementation.',
        result.files_changed && result.files_changed.length ? result.files_changed : scoutFiles, 'Fix', tests.output_tail, job)
      let out, model = a.tier.model
      if (a.engine === 'claude') {
        out = await runClaude(a.tier, hp)
        if (out.limited) {
          await bash(`${PY('engine_state.py')} mark-limit --engine claude --message ${q(`claude usage limit during ${job.taskId}`)}`, 'mark-limit:claude', 'Fix')
          fallbackEvents.push({ phase: 'fix', from: 'claude', to: null, reason: 'claude usage limit during fix' })
        }
      } else {
        // Pinned to the chosen engine: a limit here stops the ladder instead of moving on.
        const st = await runStep('implementation', 'Fix', { job, handoff: hp, exclude: ENGINES.filter(e => e !== a.engine), eventPhase: 'fix' })
        out = asRun(st)
        model = st.model || model
      }
      enginesUsed.add(a.engine)
      wrote(model)
      if (out.paused) return halt(out.summary, result.files_changed || [])
      if (out.limited) break
      fixEvents.push({ engine: a.engine, model, why: a.why })
      result.files_changed = [...new Set([...(result.files_changed || []), ...(out.files_changed || [])])]
      tests = await runTests(`test:after-${a.engine}`, 'Fix')
    }
    if (!tests.passed) {
      if (task) return halt(`tests still fail after the fix ladder (exit ${tests.exit_code})`, result.files_changed || [])
      requiresHumanReview = true
    }
  }
  return { result, tests, engine, tier, models: [...own] }
}

function taskStopSummary(job, why) {
  const done = taskResults.map(t => t.id).join(', ') || 'none'
  return `Split plan stopped at task ${job.id} (still pending): ${why}. Tasks done: ${done}; their edits stay in the tree. ` +
    `Rerun /smart-task with task_id: ${TASK_ID} to resume at ${job.id}.`
}

let engine = impl.engine
let tier = { model: impl.model, effort: impl.effort }
let result = null
let tests = null
if (SPLIT) {
  // One task after another in dependency order, each routed at its own tier; one review at ROUTE afterwards.
  const files = new Set()
  let next = SPLIT.next
  while (next) {
    // plan.json is read back from disk: only a validated id and tier reach a command line.
    if (!/^t\d{1,2}$/.test(next.id) || !['standard', 'complex', 'critical'].includes(next.tier)) {
      return stop(`Split plan: task ${JSON.stringify(next.id)} has an invalid id or tier ${JSON.stringify(next.tier)}; check plan.json.`, [...files])
    }
    const job = taskJob(next)
    log(`task ${next.id} (${next.tier}) starts`)
    const r = await implement(job, null)
    if (r.stopped) return r.stopped
    ;({ result, tests, engine, tier } = r)
    for (const f of result.files_changed || []) files.add(f)
    taskResults.push({ id: next.id, tier: next.tier, engine, model: tier.model, tests: tests.skipped ? 'skipped' : 'passed' })
    log(`task ${next.id} done on ${engine} ${tier.model}`)
    const n = await bash(`${PY('orchestrate.py')} plan --task-id ${q(TASK_ID)} --next --done ${q(next.id)}` +
      r.models.map(m => ` --model ${q(m)}`).join(''), 'plan:next', 'Implement')
    const out = n.exit_code === 0 ? parseJson(n.stdout, 'plan:next') : { status: 'failed', reason: n.stderr.slice(-300) }
    if (out.status === 'failed') return stop(`Split plan: recording ${next.id} failed (${out.reason}).`, [...files])
    next = out.status === 'next' ? out.task : null
    if (out.status === 'complete') {
      for (const m of out.implementation_models) writers.add(m)  // includes an earlier run's tasks
      if (ROUTES.indexOf(out.top_tier) > ROUTES.indexOf(ROUTE)) {
        log(`review at ${out.top_tier}: a task was floored above ${ROUTE}`)
        ROUTE = out.top_tier
      }
    }
  }
  if (resumed) {
    // Earlier runs' edits are uncommitted: list what git sees, the same changes the review reads.
    // quotepath=off: raw names, not quoted escapes; --cached: a repo with no commit yet has no HEAD to diff against.
    const g = await bash('git -c core.quotepath=off diff --name-only --relative HEAD 2>/dev/null || ' +
      'git -c core.quotepath=off diff --name-only --relative --cached; git -c core.quotepath=off ls-files --others --exclude-standard',
    'files:git', 'Implement')
    if (g.exit_code !== 0) log(`git could not list the uncommitted changes (exit ${g.exit_code}); files_changed may be incomplete`)
    for (const f of g.stdout.split('\n').map(l => l.trim())) if (f && !f.startsWith('.claude/')) files.add(f)
  }
  if (!result) {
    // Every task was done in an earlier run: only the tests and the review are left.
    engine = 'none'
    tier = { model: null, effort: null }
    tests = testCommand ? await runTests('test', 'Test') : { command: null, skipped: true }
    if (!tests.skipped && !tests.passed) {
      return stop(`Split plan: every task is done but the tests fail (exit ${tests.exit_code}). ` +
        `Fix them, then rerun /smart-task with task_id: ${TASK_ID} for the review.`, [...files])
    }
    result = { ok: true, status: 'done', summary: '' }
  }
  const last = result.summary ? `; last: ${result.summary}` : ''
  result = { ...result, files_changed: [...files], summary: `Tasks ${taskResults.map(t => t.id).join(', ')} done${last}` }
} else {
  const handoff = ARGS.handoff && /^[A-Za-z0-9._\/-]+\.md$/.test(ARGS.handoff) ? ARGS.handoff : null
  const r = await implement(MAIN, { engine, tier, handoff })
  if (r.stopped) return r.stopped
  ;({ result, tests, engine, tier } = r)
}

// ---------------------------------------------------------------------------
phase('Review')
// The first routing assumed the routed implementer; re-route once the actual writers differ or an engine hit its limit.
if (ROUTE !== 'trivial' && (taskResults.length || fallbackEvents.length || writers.size > 1 || tier.model !== routing.IMPLEMENTATION.model)) {
  routing = await routeAll('Review', [...writers])
}
let review = routing.REVIEW
let reviewFindings = []
let reviewEngine = review.engine
let styleFindings = []
const styleRoute = routing.STYLE_REVIEW
const styleReview = styleRoute.engine !== 'none' && (result.files_changed || []).length > 0
if (review.requires_human_review) requiresHumanReview = true

const SKIP_NOTE = '\nThe style review is skipped: also cover standards, best-practice and reduction.'
const reviewBrief = `Objective: ${TASK}
Task id: ${TASK_ID}; route: ${ROUTE}; implemented by: ${[...enginesUsed].join(' then ')}.
Review the current uncommitted changes (git diff HEAD plus untracked files outside .claude/).
Files reported changed: ${(result.files_changed || []).join(', ') || '(see diff)'}
Tests: ${tests.skipped ? 'not configured' : `${tests.command} → exit ${tests.exit_code}\n${tests.output_tail}`}${styleReview ? '' : SKIP_NOTE}`

// Runs the configured lint command and returns its output for the style reviewer.
let lintResult = { skipped: true }
async function runLint() {
  const lintCommand = ((CONFIG.commands || {}).lint || '').trim()
  if (!lintCommand) return 'not configured'
  const l = await bash(`out=$( ( ${lintCommand} ) 2>&1 ); code=$?; printf '%s' "$out" | tail -c 4000; exit $code`, 'lint', 'Review', 600000)
  lintResult = { command: lintCommand, exit_code: l.exit_code, passed: l.exit_code === 0, output_tail: l.stdout.slice(-2000) }
  return l.stdout
}

// Cheap standards/best-practice/reduction pass: Claude's style-reviewer, else one runner call on Codex/OpenRouter.
// Returns findings, [] when it is handed to the main review, or null when it failed.
async function runStyleReview() {
  if (!styleReview) return []
  const brief = `${reviewBrief}\nLint output (do not repeat these findings):\n${await runLint()}`
  let tier = styleRoute
  if (styleRoute.engine !== 'claude') {
    const s = await runStep('style_review', 'Review', { brief, files: result.files_changed || [], implModels: [...writers] })
    if (s.status === 'done') return s.findings
    if (s.status === 'blocked') return []  // the router hands style to the main review
    if (s.status !== 'agent') return null
    tier = s
  }
  const r = await agent(brief, {
    agentType: `${PLUGIN}:style-reviewer`, label: 'review:style', phase: 'Review', schema: FINDINGS_SCHEMA, model: tier.model, effort: tier.effort,
  })
  return r ? r.findings : null
}

// Main review: Claude's reviewer agent, else one runner call on Codex/OpenRouter (it falls back on a limit).
// Returns findings, or null when the work stays unreviewed (an error or an OpenRouter pause).
async function runMainReview() {
  let tier = review
  if (review.engine !== 'claude') {
    const s = await runStep('review', 'Review', { brief: reviewBrief, files: result.files_changed || [], implModels: [...writers], styleSkipped: !styleReview })
    if (s.status === 'blocked') { requiresHumanReview = true; return [] }
    reviewEngine = s.engine
    if (s.status === 'done') return s.findings
    if (s.status !== 'agent') return null
    tier = s
  }
  const r = await agent(reviewBrief, {
    agentType: `${PLUGIN}:reviewer`, label: 'review:claude', phase: 'Review', schema: FINDINGS_SCHEMA, model: tier.model, effort: tier.effort,
  })
  return r ? r.findings : null
}

if (!result.ok && result.status !== 'partial') {
  reviewEngine = 'none'
  log('review skipped: implementation did not complete')
} else if (ROUTE === 'trivial') {
  // No model review for trivial work: tests and lint are the gate.
  reviewEngine = 'none'
  await runLint()
  if (lintResult.passed === false) requiresHumanReview = true
  log('review skipped: trivial task')
} else if (review.engine !== 'none') {
  ;[reviewFindings, styleFindings] = await Promise.all([runMainReview(), runStyleReview()])
}
if (reviewFindings === null) { reviewFindings = []; requiresHumanReview = true; log('review agent failed; human review required') }
if (styleFindings === null) { styleFindings = []; requiresHumanReview = true; log('style review failed; human review required') }
if (reviewFindings.some(f => f.severity === 'blocker')) requiresHumanReview = true
const SEVERITY = ['blocker', 'high', 'medium', 'low']
const rank = f => (SEVERITY.indexOf(f.severity) + 5) % 5  // unknown severities sort last
reviewFindings = [...reviewFindings, ...styleFindings].sort((a, b) => rank(a) - rank(b))

// ---------------------------------------------------------------------------
phase('Finalize')
const success = result.ok && (tests.skipped || tests.passed)
// A passed review closes a split plan: a later rerun with this task id plans afresh instead of reviewing again.
if (SPLIT && success && reviewEngine !== 'none' && !requiresHumanReview) {
  const m = await bash(`${PY('orchestrate.py')} plan --task-id ${q(TASK_ID)} --next --reviewed`, 'plan:reviewed', 'Finalize')
  if (m.exit_code !== 0) log(`could not mark the split plan reviewed (exit ${m.exit_code}): a rerun with this task id reviews again`)
}
const limitedEngines = new Set(fallbackEvents.map(e => e.from))
const records = [...enginesUsed, reviewEngine]
  .filter((e, i, all) => e !== 'none' && all.indexOf(e) === i && !limitedEngines.has(e))
  .map(e => `${PY('engine_state.py')} record-result --engine ${e} --task-id ${q(TASK_ID)} --status ${success ? 'success' : 'failed'} > /dev/null`)
if (records.length) await bash(records.join(' && '), 'record-result', 'Finalize')

// ---------------------------------------------------------------------------
// Docs: once the work passed tests and review, a cheap pass keeps the AI instruction docs current.
let docs = { engine: 'none', changed: false, files: [] }

// The docs pass's lists, when it returns them: what it checked and left alone, and README-type docs for a human.
const docsLists = d => Object.fromEntries(['verified', 'user_docs']
  .filter(k => d && Array.isArray(d[k]) && d[k].length).map(k => [k, d[k].map(String)]))

async function docsPass() {
  const changed = result.files_changed || []
  let brief = `Task (${ROUTE}): ${TASK}\nSummary: ${result.summary}\nFiles changed: ${changed.join(', ')}\n` +
    'The changes are uncommitted: read them with git diff HEAD and git status.'
  // The deterministic report names the docs to check; it stays on disk, never relayed through bash().
  const reportPath = `${RUN}/docs-report.json`
  let rep = { exit_code: 'helper failed' }
  try {  // optional: a helper hiccup here must not lose a task whose work, tests and review already passed
    rep = await bash(`mkdir -p ${q(RUN)}; ${PY('docs_check.py')} report > ${q(reportPath)}; code=$?; ` +
      `[ $code -le 1 ] || rm -f ${q(reportPath)}; exit $code`, 'docs:report', 'Docs')
  } catch (e) { /* logged below as unavailable */ }
  if (rep.exit_code === 0 || rep.exit_code === 1) brief += `\nStart from the docs-sync report at ${reportPath}.`
  else log(`docs report unavailable (exit ${rep.exit_code}); doc-updater checks without it`)
  const dr = await routeRole('docs', [], 'Docs')
  if (dr.engine === 'none' || dr.scope === 'single_atomic_task' || dr.requires_human_review) {
    log(`docs skipped: ${dr.engine === 'none' ? dr.reason : `${dr.engine} is constrained`}`)
    return
  }
  let tier = dr
  if (dr.engine !== 'claude') {
    const s = await runStep('docs', 'Docs', { brief: `${DOC_RULES}\n\n${brief}\nPrint that JSON as your last line.` })
    if (s.status === 'paused') {
      requiresHumanReview = true
      docs = { engine: s.engine, changed: false, files: [], paused: pausedSummary(s) }
      return
    }
    if (s.status === 'done') {
      let d = null
      try { d = parseJson(s.answer, 'docs') } catch (e) { /* no JSON: fall back to the files it changed */ }
      const touched = s.files_changed || []
      const files = d && Array.isArray(d.files) ? d.files : touched
      docs = { engine: s.engine, changed: d ? Boolean(d.changed) : files.length > 0, files, ...docsLists(d) }
      // The scope is enforced only by the prompt and the docs pass runs after review: any reported or
      // changed file outside it needs a human.
      const outside = [...new Set([...files, ...touched])].map(f => String(f).replace(/^\.\//, '')).filter(f => !DOC_SCOPE.test(f))
      if (outside.length) {
        docs.out_of_scope = outside
        requiresHumanReview = true
        log(`docs pass changed files outside its scope: ${outside.join(', ')}; human review required`)
      }
      return
    }
    if (s.status !== 'agent') { log(`docs ${s.status} (${s.engine}); docs unchecked`); return }
    tier = s
  }
  const d = await agent(brief, {
    agentType: `${PLUGIN}:doc-updater`, label: 'docs', phase: 'Docs', schema: DOCS_SCHEMA, model: tier.model, effort: tier.effort,
  })
  if (d) docs = { engine: 'claude', changed: Boolean(d.changed), files: d.files || [], ...docsLists(d) }
  else log('doc updater failed; docs unchecked')
}

// docs_sync.doc_updater (set in /setup): an absent key means on; only the boolean true keeps the pass on, so a
// mistyped value (for example the string "false") turns it off rather than running it unchecked.
const DOC_UPDATER = !('doc_updater' in (CONFIG.docs_sync || {})) || CONFIG.docs_sync.doc_updater === true
if (ROUTE !== 'trivial' && DOC_UPDATER && success && !requiresHumanReview && (result.files_changed || []).length) {
  phase('Docs')
  await docsPass()
}

return {
  task_id: TASK_ID,
  route: ROUTE,
  implementation_engine: engine,
  implementation_model: tier.model,
  writers: [...writers],
  implementation_effort: tier.effort,
  review_engine: reviewEngine,
  review_findings: reviewFindings,
  files_changed: result.files_changed || [],
  tests,
  lint: lintResult,
  docs,
  fallback_events: fallbackEvents,
  reroute_events: rerouteEvents,
  fix_events: fixEvents,
  requires_human_review: requiresHumanReview,
  summary: result.summary,
  remaining_work: result.remaining_work || '',
  handoffs,
  tasks: taskResults,
}
