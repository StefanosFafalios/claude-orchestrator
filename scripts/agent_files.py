#!/usr/bin/env python3
"""Share a project's rules, skills, commands and agents between Claude and Codex.

Rules live in ``docs/agents/rules/`` and skills in ``.agents/skills/`` (Codex reads both kinds of place natively for
skills); ``.claude/rules/`` and ``.claude/skills/`` hold relative links to them. Commands become skills. Codex agents
in ``.codex/agents/`` are generated from ``.claude/agents/``. Dry run by default; ``--apply`` acts. Every action is
idempotent, so an interrupted ``--apply`` is finished by the next one.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from engine_state import project_dir

RULES, CLAUDE_RULES = "docs/agents/rules", ".claude/rules"
SKILLS, CLAUDE_SKILLS = ".agents/skills", ".claude/skills"
COMMANDS = ".claude/commands"
AGENTS, CODEX_AGENTS = ".claude/agents", ".codex/agents"
HEADER = "# Generated from {} by agent_files.py; edit that file."
HEADER_RE = re.compile(r"# Generated from (\S+) by agent_files\.py; edit that file\.")
EFFORTS = ("low", "medium", "high")
CLAUDE_ONLY = re.compile(r"\$ARGUMENTS|\$[1-9](?!\w|[.,]\d)|^!`|(?:^|\s)@[\w./-]+", re.M)  # not prices: $1.19
WRITE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
READ_ONLY = "\n\nRead-only: do not create, edit or delete files."
EXPLICIT_ONLY = "policy:\n  allow_implicit_invocation: false\n"  # Codex runs the skill only when asked by name


def _front(text: str):
    """``(frontmatter lines, body)``; ``(None, text)`` without a closed frontmatter block."""
    lines = text.split("\n")
    if lines and lines[0].strip() == "---":
        for i, line in enumerate(lines[1:], 1):
            if line.strip() == "---":
                return lines[1:i], "\n".join(lines[i + 1:])
    return None, text


def _block(front, key: str):
    """``(value, indented lines that follow it)`` for a top-level key, ``(None, [])`` when absent."""
    front = front or []
    for i, line in enumerate(front):
        if line.startswith(key + ":"):
            rest = []
            for item in front[i + 1:]:
                if item[:1] not in (" ", "\t") and item.strip() and not item.startswith("- "):
                    break  # the next key; a zero-indented "- item" still belongs to this one
                rest.append(item.rstrip())
            return line[len(key) + 1:].strip(), rest
    return None, []


def _field(front, key: str) -> str | None:
    value, rest = _block(front, key)
    if value and value[0] in "|>":  # a block scalar: literal keeps line breaks, folded joins with spaces
        first = next((r for r in rest if r.strip()), "")
        lines = [r[len(first) - len(first.lstrip()):] for r in rest]  # dedent by the first line's indent
        if value[0] == "|":
            return "\n".join(lines).strip("\n")
        return "\n".join(" ".join(p.split("\n")) for p in "\n".join(lines).strip("\n").split("\n\n"))
    if value and len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def _tools(front) -> set | None:
    """The agent's ``tools:`` names, ``None`` when it has no limit."""
    value, rest = _block(front, "tools")
    if value is None:
        return None
    items = value.strip("[]").split(",") if value else [r.strip()[2:] for r in rest if r.strip().startswith("- ")]
    names = {t.strip().strip("'\"").split("(")[0].strip() for t in items} - {""}  # Bash(git log:*) is Bash
    return names if names or value == "[]" else None  # tools: [] means no tools at all


def _toml(value: str) -> str:
    """A TOML basic string: JSON's escapes are valid TOML, and TOML also forbids a raw DEL."""
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def as_skill(name: str, text: str) -> str:
    """``text`` with ``name: <name>`` in its frontmatter (Codex requires it); unchanged when a name is set."""
    front, body = _front(text)
    if _field(front, "name"):
        return text
    return "\n".join(["---", f"name: {name}"] + (front or []) + ["---"]) + "\n" + body


def codex_agent(source_rel: str, text: str) -> str | None:
    """The Codex agent TOML for a Claude agent file; ``None`` when it has no ``description``.

    The Claude model is left out (Claude model names mean nothing to Codex, so the agent inherits Codex's model).
    A ``tools:`` limit without an editing tool becomes a read-only instruction: a Codex agent cannot set its own
    sandbox, and its shell stays on because Codex reads files through it.
    """
    front, body = _front(text)
    description = _field(front, "description")
    if not description:
        return None
    effort, tools = _field(front, "effort"), _tools(front)
    if tools is not None and not tools & WRITE_TOOLS:
        body = body.rstrip("\n") + READ_ONLY + "\n"
    lines = [HEADER.format(source_rel), f"name = {_toml(_field(front, 'name') or Path(source_rel).stem)}",
             f"description = {_toml(description)}"]
    if effort in EFFORTS:
        lines.append(f"model_reasoning_effort = {_toml(effort)}")
    lines.append(f"developer_instructions = {_toml(body)}")
    return "\n".join(lines) + "\n"


def _generated_source(path: Path) -> str | None:
    """The source a generated TOML names in its header, ``None`` for a hand-written file."""
    try:
        match = HEADER_RE.fullmatch(path.read_text(encoding="utf-8").split("\n", 1)[0])
    except (OSError, UnicodeDecodeError):
        return None
    return match.group(1) if match else None


def _generated(root: Path) -> dict:
    """The generated TOMLs: target rel -> the source its header names."""
    generated = {}
    for path in sorted((root / CODEX_AGENTS).glob("*.toml")) if (root / CODEX_AGENTS).is_dir() else []:
        source = _generated_source(path)
        if source:
            generated[path.relative_to(root).as_posix()] = source
    return generated


def _newer(target: Path, source: Path) -> bool:
    """True when ``target`` was written after ``source`` last changed, so it cannot have drifted from it."""
    try:
        return target.stat().st_mtime_ns > source.stat().st_mtime_ns
    except OSError:
        return False


def _pairs(root: Path, skip=None) -> list:
    """``(source rel, target rel, wanted TOML or None)`` per Claude agent, leaving out pairs ``skip(source, target)``
    accepts so their files are never read."""
    sources = sorted((root / AGENTS).glob("*.md")) if (root / AGENTS).is_dir() else []
    pairs = []
    for path in sources:
        rel, target = path.relative_to(root).as_posix(), f"{CODEX_AGENTS}/{path.stem}.toml"
        if skip and skip(rel, target):
            continue
        text = _read(path)
        pairs.append((rel, target, text if text is None else codex_agent(rel, text)))
    return pairs


def _agent_plan(root: Path) -> list:
    pairs, generated = _pairs(root), _generated(root)
    actions = []
    for source, target, wanted in pairs:
        path = root / target
        if wanted is None:
            reason = "unreadable" if _read(root / source) is None else "no description"
            actions.append(_act("agent", "warn", source, target, f"{reason}; no Codex agent is generated"))
            if target in generated and reason == "no description":  # never leave an agent the source no longer defines
                actions.append(_act("agent", "remove", target, target))
        elif path.exists() and target not in generated:
            actions.append(_act("agent", "conflict", target, target, "a hand-written Codex agent"))
        elif not path.exists() or _read(path) != wanted:
            actions.append(_act("agent", "generate", source, target))
    for target, source in generated.items():
        if not (root / source).is_file():
            actions.append(_act("agent", "remove", target, target))
    return actions


def stale_mirrors(root: Path) -> list:
    """Generated Codex agents that differ from what ``--apply`` would write now, once any has been generated."""
    generated = _generated(root)
    if not generated:  # checked first: the Stop hook calls this on every stop
        return []
    stale = [{"source": s, "target": t} for s, t, wanted in _pairs(root, skip=lambda s, t: _newer(root / t, root / s))
             if (t in generated or not (root / t).exists())
             and (wanted is None and t in generated and _read(root / s) is not None
                  or wanted is not None and (not (root / t).exists() or _read(root / t) != wanted))]
    stale += [{"source": s, "target": t} for t, s in generated.items() if not (root / s).is_file()]
    return sorted(stale, key=lambda e: e["target"])


def _read(path: Path) -> str | None:
    """The file's text, ``None`` when it cannot be read as UTF-8 (a dangling link, a folder, bad bytes)."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)


def _rel(target: str, link: str) -> str:
    return os.path.relpath(target, os.path.dirname(link))


def _act(kind, action, source, target, reason=None) -> dict:
    return dict({"kind": kind, "action": action, "source": source, "target": target}, **({"reason": reason} if reason else {}))


def _warnings(kind: str, rel: str, text: str) -> list:
    found = sorted({m.group().strip() for m in CLAUDE_ONLY.finditer(text)})
    return [_act(kind, "warn", rel, rel, f"uses Claude-only syntax ({', '.join(found)}); check it under Codex")] if found else []


def _linked(root: Path, kind: str, shared_dir: str, link_dir: str, names: list, skip: set) -> list:
    """Link, move or remove actions for one shared/link folder pair."""
    actions = []
    for name in names:
        if name in skip:
            continue
        shared, link = f"{shared_dir}/{name}", f"{link_dir}/{name}"
        s, l_ = root / shared, root / link
        if l_.is_symlink():
            if os.readlink(l_) != _rel(shared, link):
                actions.append(_act(kind, "conflict", link, shared, "a link that points elsewhere"))
            elif not s.exists():
                actions.append(_act(kind, "remove", link, link))
            continue
        if l_.exists():
            if s.exists() or os.path.lexists(s):
                actions.append(_act(kind, "conflict", link, shared, f"{shared} already exists"))
            elif (kind == "rule") != l_.is_file():
                actions.append(_act(kind, "conflict", link, shared, "not a rule file" if kind == "rule" else "not a skill folder"))
            else:
                actions.append(_act(kind, "move", link, shared))
        elif s.exists():
            actions.append(_act(kind, "link", shared, link))
    return actions


def _names(root: Path, *dirs: str, suffix: str = "") -> list:
    found = set()
    for d in dirs:
        if (root / d).is_dir():
            found |= {p.name for p in (root / d).iterdir() if p.name.endswith(suffix)
                      and not p.name.endswith(".tmp") and not p.name.startswith(".")}  # .DS_Store, editor files
    return sorted(found)


MANAGED = {RULES: ("rule",), CLAUDE_RULES: ("rule",), SKILLS: ("skill", "command"), CLAUDE_SKILLS: ("skill", "command"),
           COMMANDS: ("command",), AGENTS: ("agent",), CODEX_AGENTS: ("agent",)}
KINDS = ("rule", "skill", "command", "agent")


def plan(root: Path, kinds=None) -> list:
    """Every action needed to share the project's rules, skills, commands and agents (see the module docstring).

    ``kinds`` limits the plan to those kinds. A managed folder that is a link, or that resolves outside the project,
    is a conflict and blocks its kinds: acting through it would change files other projects share.
    """
    kinds, actions = set(kinds or KINDS), []
    for rel, owners in MANAGED.items():
        path = root / rel
        if not kinds & set(owners):
            continue
        try:  # resolve() also follows a linked parent such as .claude when the folder does not exist yet
            outside = path.is_symlink()
            path.resolve().relative_to(root.resolve())
        except (OSError, ValueError):
            outside = True
        if outside:
            actions.append(_act(owners[0], "conflict", rel, rel, "a linked or outside folder; share it by hand"))
            kinds -= set(owners)
    return actions + _plan(root, kinds)


def _plan(root: Path, kinds: set) -> list:
    if not kinds & {"rule", "skill", "command"}:
        return _agent_plan(root) if "agent" in kinds else []
    actions = []
    for name in _names(root, CLAUDE_RULES):
        path = root / CLAUDE_RULES / name
        if not name.endswith(".md") and not path.is_symlink():
            actions.append(_act("rule", "conflict", f"{CLAUDE_RULES}/{name}", f"{RULES}/{name}", "not a top-level .md rule"))
    actions += _linked(root, "rule", RULES, CLAUDE_RULES, _names(root, RULES, CLAUDE_RULES, suffix=".md"), set())

    converting, commands = set(), root / COMMANDS
    for path in sorted(commands.rglob("*")) if commands.is_dir() else []:
        rel = path.relative_to(root).as_posix()
        if path.is_dir() or path.suffix != ".md":
            continue
        if path.parent != commands:
            actions.append(_act("command", "conflict", rel, rel, "a nested command; move it by hand"))
            continue
        name, text = path.stem, _read(path)
        if text is None:
            actions.append(_act("command", "warn", rel, rel, "unreadable; left as it is"))
            continue
        skill = root / SKILLS / name / "SKILL.md"
        taken = os.path.lexists(root / SKILLS / name) or os.path.lexists(root / CLAUDE_SKILLS / name)
        if taken and not (skill.is_file() and _read(skill) == as_skill(name, text)):
            actions.append(_act("command", "conflict", rel, f"{SKILLS}/{name}/SKILL.md", f"a skill named {name} exists"))
            continue
        converting.add(name)
        actions.append(_act("command", "convert", rel, f"{SKILLS}/{name}/SKILL.md"))
        actions += _warnings("command", rel, text)

    skill_actions = _linked(root, "skill", SKILLS, CLAUDE_SKILLS, _names(root, SKILLS, CLAUDE_SKILLS), converting)
    for act in list(skill_actions):
        if act["action"] not in ("link", "move"):
            continue
        source = root / act["source"] / "SKILL.md"
        text = _read(source) or ""
        name = act["source"].rsplit("/", 1)[1]
        shared = f"{SKILLS}/{name}/SKILL.md"
        if text and as_skill(name, text) != text:
            skill_actions.insert(skill_actions.index(act) + 1, _act("skill", "add_name", shared, shared))
        if not _field(_front(text)[0], "description"):
            skill_actions.append(_act("skill", "warn", shared, shared, "no description; Codex skips the skill"))
        if act["action"] == "move":
            skill_actions += _warnings("skill", shared, text)
    for name in _names(root, SKILLS):  # an already shared and linked skill that still lacks a name
        skill = root / SKILLS / name / "SKILL.md"
        shared = f"{SKILLS}/{name}/SKILL.md"
        text = _read(skill) if skill.is_file() else None
        if name not in converting and text and not any(a["source"] == f"{SKILLS}/{name}" for a in skill_actions) \
                and as_skill(name, text) != text:
            skill_actions.append(_act("skill", "add_name", shared, shared))
    actions += _old_conversions(root, converting)
    keep = [a for a in actions + skill_actions if a["kind"] in kinds]
    return keep + (_agent_plan(root) if "agent" in kinds else [])


def _converted_names(root: Path) -> set:
    """Names whose command file a commit deleted while adding the same-named shared skill: an earlier ``--apply``
    conversion. Empty outside git or without that history (a shallow clone)."""
    try:
        out = subprocess.run(["git", "-c", "core.quotePath=false", "log", "--name-status", "--no-renames", "--relative",
                              "--format=%x01", "--", COMMANDS, SKILLS], cwd=root, capture_output=True, text=True,
                             check=False, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return set()
    if out.returncode != 0:
        return set()
    names = set()
    for commit in out.stdout.split("\x01"):
        deleted, added = set(), set()
        for line in commit.splitlines():
            status, _, path = line.partition("\t")
            if status == "D" and path.startswith(COMMANDS + "/") and path.endswith(".md"):
                deleted.add(path[len(COMMANDS) + 1:-3])
            elif status == "A" and path.startswith(SKILLS + "/") and path.endswith("/SKILL.md"):
                added.add(path[len(SKILLS) + 1:-len("/SKILL.md")])
        names |= deleted & added
    return names


def _old_conversions(root: Path, converting: set) -> list:
    """Skills converted from commands before 0.24.2, which wrote no Codex policy: add the explicit-only one."""
    names = [n for n in _names(root, SKILLS) if n not in converting and not (root / SKILLS / n).is_symlink()
             and (root / SKILLS / n / "SKILL.md").is_file()
             and not os.path.lexists(root / SKILLS / n / "agents" / "openai.yaml")
             and not os.path.lexists(root / COMMANDS / f"{n}.md")]
    converted = _converted_names(root) if names else set()  # git only when a candidate exists
    return [_act("command", "explicit_only", f"{COMMANDS}/{n}.md", f"{SKILLS}/{n}/agents/openai.yaml",
                 "converted from a command before 0.24.2 (git history); Codex should run it only when asked")
            for n in names if n in converted]


def _do(root: Path, act: dict) -> None:
    source, target = root / act["source"], root / act["target"]
    if act["action"] == "link":
        os.symlink(_rel(act["source"], act["target"]), target)
    elif act["action"] == "move":
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, target)
        os.symlink(_rel(act["target"], act["source"]), source)
    elif act["action"] == "remove":
        os.unlink(target)
    elif act["action"] == "add_name":
        _write(target, as_skill(target.parent.name, target.read_text(encoding="utf-8")))
    elif act["action"] == "explicit_only":
        _write(target, EXPLICIT_ONLY)
    elif act["action"] == "generate":
        _write(target, codex_agent(act["source"], source.read_text(encoding="utf-8")))
    elif act["action"] == "convert":
        name = source.stem
        _write(target, as_skill(name, source.read_text(encoding="utf-8")))
        policy = target.parent / "agents" / "openai.yaml"
        if not os.path.lexists(policy):  # a hand-written policy is the owner's choice
            _write(policy, EXPLICIT_ONLY)
        link = root / CLAUDE_SKILLS / name
        if not os.path.lexists(link):
            link.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(_rel(f"{SKILLS}/{name}", f"{CLAUDE_SKILLS}/{name}"), link)
        source.unlink()


def apply(root: Path, actions: list) -> list:
    """Run every action except ``conflict`` and ``warn``; a failure is reported and the rest still run."""
    results = []
    for act in actions:
        if act["action"] in ("conflict", "warn"):
            continue
        try:
            (root / act["target"]).parent.mkdir(parents=True, exist_ok=True)
            _do(root, act)
            results.append({"action": act["action"], "target": act["target"], "ok": True})
        except OSError as exc:
            results.append({"action": act["action"], "target": act["target"], "ok": False, "error": str(exc)})
    return results


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="carry out the plan (default: dry run)")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--root", type=Path, default=None)
    parser.add_argument("--kind", action="append", choices=KINDS, help="only this kind (repeatable)")
    args = parser.parse_args(argv)
    root = (args.root or project_dir()).resolve()
    if not root.is_dir():
        print(f"agent_files: not a directory: {root}", file=sys.stderr)
        return 2
    actions = plan(root, args.kind)
    results = apply(root, actions) if args.apply else []
    if args.json:
        print(json.dumps({"plan": actions, "results": results}, indent=2))
        return 0
    for act in actions:
        print(f"{act['action']} {act['kind']} {act['source']} -> {act['target']}" + (f"  ({act['reason']})" if "reason" in act else ""))
    for res in results:
        print(f"{'done' if res['ok'] else 'failed'}: {res['action']} {res['target']}" + (f" ({res['error']})" if not res["ok"] else ""))
    if not actions:
        print("Nothing to share.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
