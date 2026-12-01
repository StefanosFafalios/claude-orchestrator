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
CLAUDE_ONLY = re.compile(r"\$ARGUMENTS|\$[1-9]\b|^!`|(?:^|\s)@[\w./-]+", re.M)


def _front(text: str):
    """``(frontmatter lines, body)``; ``(None, text)`` without a closed frontmatter block."""
    lines = text.split("\n")
    if lines and lines[0].strip() == "---":
        for i, line in enumerate(lines[1:], 1):
            if line.strip() == "---":
                return lines[1:i], "\n".join(lines[i + 1:])
    return None, text


def _field(front, key: str) -> str | None:
    for line in front or []:
        if line.startswith(key + ":"):
            value = line[len(key) + 1:].strip()
            return value[1:-1] if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"" else value
    return None


def as_skill(name: str, text: str) -> str:
    """``text`` with ``name: <name>`` in its frontmatter (Codex requires it); unchanged when a name is set."""
    front, body = _front(text)
    if _field(front, "name"):
        return text
    return "\n".join(["---", f"name: {name}"] + (front or []) + ["---"]) + "\n" + body


def codex_agent(source_rel: str, text: str) -> str | None:
    """The Codex agent TOML for a Claude agent file; ``None`` when it has no ``description``.

    The Claude model is left out (Claude model names mean nothing to Codex, so the agent inherits Codex's model).
    JSON strings are valid TOML basic strings.
    """
    front, body = _front(text)
    description = _field(front, "description")
    if not description:
        return None
    effort = _field(front, "effort")
    lines = [HEADER.format(source_rel), f"name = {json.dumps(_field(front, 'name') or Path(source_rel).stem, ensure_ascii=False)}",
             f"description = {json.dumps(description, ensure_ascii=False)}"]
    if effort in EFFORTS:
        lines.append(f"model_reasoning_effort = {json.dumps(effort)}")
    lines.append(f"developer_instructions = {json.dumps(body, ensure_ascii=False)}")
    return "\n".join(lines) + "\n"


def _generated_source(path: Path) -> str | None:
    """The source a generated TOML names in its header, ``None`` for a hand-written file."""
    try:
        match = HEADER_RE.fullmatch(path.read_text(encoding="utf-8").split("\n", 1)[0])
    except (OSError, UnicodeDecodeError):
        return None
    return match.group(1) if match else None


def _agent_files(root: Path):
    """``(source rel, target rel, wanted TOML or None)`` per Claude agent, and the generated TOMLs by target."""
    sources = sorted((root / AGENTS).glob("*.md")) if (root / AGENTS).is_dir() else []
    pairs = []
    for path in sources:
        rel, text = path.relative_to(root).as_posix(), _read(path)
        pairs.append((rel, f"{CODEX_AGENTS}/{path.stem}.toml", text if text is None else codex_agent(rel, text)))
    generated = {}
    for path in sorted((root / CODEX_AGENTS).glob("*.toml")) if (root / CODEX_AGENTS).is_dir() else []:
        source = _generated_source(path)
        if source:
            generated[path.relative_to(root).as_posix()] = source
    return pairs, generated


def _agent_plan(root: Path) -> list:
    pairs, generated = _agent_files(root)
    actions = []
    for source, target, wanted in pairs:
        path = root / target
        if wanted is None:
            reason = "unreadable" if _read(root / source) is None else "no description"
            actions.append(_act("agent", "warn", source, target, f"{reason}; no Codex agent is generated"))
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
    pairs, generated = _agent_files(root)
    if not generated:
        return []
    stale = [{"source": s, "target": t} for s, t, wanted in pairs if wanted is not None
             and (t in generated or not (root / t).exists())
             and (not (root / t).exists() or _read(root / t) != wanted)]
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
            found |= {p.name for p in (root / d).iterdir() if p.name.endswith(suffix) and not p.name.endswith(".tmp")}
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
    keep = [a for a in actions + skill_actions if a["kind"] in kinds]
    return keep + (_agent_plan(root) if "agent" in kinds else [])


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
    elif act["action"] == "generate":
        _write(target, codex_agent(act["source"], source.read_text(encoding="utf-8")))
    elif act["action"] == "convert":
        name = source.stem
        _write(target, as_skill(name, source.read_text(encoding="utf-8")))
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
