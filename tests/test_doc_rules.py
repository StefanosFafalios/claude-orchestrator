"""doc_rules.py: path-scoped rules and nested contexts for a list of files."""

import json
import subprocess
import sys

import doc_rules
from conftest import ROOT


def _rule(root, name, paths, body):
    front = "" if paths is None else "---\npaths:\n" + "".join(f'  - "{p}"\n' for p in paths) + "---\n"
    path = root / "docs/agents/rules" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(front + body + "\n")
    return path


def _tree(root):
    _rule(root, "py.md", ["**/*.py"], "PY RULE")
    _rule(root, "js.md", ["**/*.js"], "JS RULE")
    _rule(root, "all.md", None, "ALL RULE")
    (root / "pkg").mkdir()
    (root / "pkg/AI_CONTEXT.md").write_text("PKG CONTEXT\n")
    (root / "pkg/AGENTS.md").write_text("@AI_CONTEXT.md\n")
    (root / "docs/AI_CONTEXT.md").write_text("ROOT COMMON\n")
    (root / "AI_CONTEXT.md").write_text("ROOT\n")


def test_glob_semantics():
    for glob, path in [("src/**/*.ts", "src/a.ts"), ("src/**/*.ts", "src/x/y/a.ts"), ("*.md", "README.md"),
                       ("src/**/*.{ts,tsx}", "src/a.tsx"), ("**", "a/b/c"), ("a?.py", "ab.py")]:
        assert doc_rules.glob_match(glob, path), (glob, path)
    for glob, path in [("src/**/*.ts", "lib/a.ts"), ("src/**/*.ts", "src/a.tsx"), ("*.md", "docs/a.md"),
                       ("a?.py", "a/b.py")]:
        assert not doc_rules.glob_match(glob, path), (glob, path)


def test_rule_globs_formats(tmp_path):
    cases = {
        '---\npaths:\n  - "src/**"\n---\nbody\n': ["src/**"],
        '---\npaths: [a/*, "b/**"]\n---\nbody\n': ["a/*", "b/**"],
        '---\npaths: "a/*, b/*"\n---\nbody\n': ["a/*", "b/*"],
        "no frontmatter\n": None,
        "---\ndescription: x\n---\nbody\n": None,
        '---\npaths:\n  - "src/**"\nbody without end\n': None,
    }
    for text, expected in cases.items():
        path = tmp_path / "r.md"
        path.write_text(text)
        assert doc_rules.rule_globs(path) == expected, text


def test_matching_rules_and_contexts(tmp_path):
    _tree(tmp_path)
    assert doc_rules.matching(tmp_path, ["pkg/a.py"]) == {
        "rules": ["docs/agents/rules/all.md", "docs/agents/rules/py.md"], "contexts": ["pkg/AI_CONTEXT.md"]}


def test_section_strips_frontmatter_and_caps(tmp_path):
    _rule(tmp_path, "py.md", ["**/*.py"], "PY RULE")
    text = doc_rules.section(tmp_path, ["a.py"])
    assert text.startswith("## Project rules")
    assert "### docs/agents/rules/py.md" in text and "PY RULE" in text and "paths:" not in text
    _rule(tmp_path, "big.md", ["**/*.py"], "x" * 13000)
    text = doc_rules.section(tmp_path, ["a.py"])
    assert "PY RULE" in text and "Also read: docs/agents/rules/big.md" in text and len(text) < 13000
    assert doc_rules.section(tmp_path, []) == ""


def test_unsafe_paths_are_ignored(tmp_path):
    _tree(tmp_path)
    assert doc_rules.matching(tmp_path, ["../x.py", "/etc/x.py", "a\\b.py", "pkg/../pkg/a.py"]) == {
        "rules": ["docs/agents/rules/all.md"], "contexts": []}


def test_cli_match(tmp_path):
    _tree(tmp_path)
    out = subprocess.run([sys.executable, str(ROOT / "scripts/doc_rules.py"), "match", "pkg/a.py"], cwd=tmp_path,
                         capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == doc_rules.matching(tmp_path, ["pkg/a.py"])


def test_links_out_of_the_root_are_skipped(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("SECRET\n")
    (outside / "AI_CONTEXT.md").write_text("OUTSIDE CONTEXT\n")
    (outside / "AGENTS.md").write_text("x\n")
    root = tmp_path / "root"
    (root / "docs/agents/rules").mkdir(parents=True)
    (root / "docs/agents/rules/x.md").symlink_to(outside / "secret.md")
    (root / "sub").symlink_to(outside)
    assert doc_rules.matching(root, ["sub/a.py"]) == {"rules": [], "contexts": []}
    assert doc_rules.section(root, ["sub/a.py"]) == ""


def test_brace_globs_in_inline_and_scalar_paths(tmp_path):
    for value in ('["src/**/*.{ts,tsx}", "b/*"]', "src/**/*.{ts,tsx}, b/*", '"src/**/*.{ts,tsx}"'):
        path = tmp_path / "r.md"
        path.write_text(f"---\npaths: {value}\n---\nbody\n")
        assert doc_rules.rule_globs(path)[0] == "src/**/*.{ts,tsx}", value


def test_body_keeps_a_dashed_first_line():
    assert doc_rules._body("--- title\nreal text\n") == "--- title\nreal text"
    assert doc_rules._body("---\npaths: x\n---\nbody\n") == "body"
    assert doc_rules._body("---\n---\nbody\n") == "body"


def test_nested_brace_globs():
    assert doc_rules.glob_match("src/*.{ts,{js,mjs}}", "src/a.mjs")
    assert doc_rules.glob_match("src/*.{ts,{js,mjs}}", "src/a.ts")
    assert not doc_rules.glob_match("src/*.{ts,{js,mjs}}", "src/a.mj")


def test_absolute_paths_inside_the_root_match(tmp_path):
    _tree(tmp_path)
    assert doc_rules.matching(tmp_path, [str(tmp_path / "pkg/a.py")]) == doc_rules.matching(tmp_path, ["pkg/a.py"])


def test_unbalanced_braces_match_literally():
    assert doc_rules.glob_match("src/{a,b.py", "src/{a,b.py")
    assert not doc_rules.glob_match("src/{a,b.py", "src/a")


def test_nested_braces_through_rule_frontmatter(tmp_path):
    _rule(tmp_path, "web.md", ["src/*.{ts,{js,mjs}}"], "WEB RULE")
    assert doc_rules.matching(tmp_path, ["src/a.mjs"])["rules"] == ["docs/agents/rules/web.md"]


def test_absolute_paths_through_links(tmp_path):
    _tree(tmp_path)
    outside = tmp_path.parent / (tmp_path.name + "-out")
    outside.mkdir()
    (tmp_path / "out").symlink_to(outside)
    (tmp_path / "inner").symlink_to(tmp_path / "pkg")
    assert doc_rules.matching(tmp_path, [str(tmp_path / "out/a.py")])["rules"] == ["docs/agents/rules/all.md"]
    assert "docs/agents/rules/py.md" in doc_rules.matching(tmp_path, [str(tmp_path / "inner/a.py")])["rules"]
