"""Shared fixtures: every test runs against a throwaway project directory."""

import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "templates" / "orchestrator.config.json"
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "hooks" / "scripts"))


@pytest.fixture(autouse=True)
def usage_files(tmp_path_factory, monkeypatch):
    """Never read the real ~/.claude or ~/.codex usage; tests write these paths instead."""
    base = tmp_path_factory.mktemp("usage")
    monkeypatch.setenv("ORCHESTRATOR_CLAUDE_USAGE_FILE", str(base / "statusline-input.json"))
    monkeypatch.setenv("CODEX_HOME", str(base / "codex"))
    monkeypatch.setenv("ORCHESTRATOR_OPENROUTER_USAGE_FILE", str(base / "openrouter-key.json"))
    monkeypatch.setenv("ORCHESTRATOR_OPENROUTER_MODELS_FILE", str(base / "openrouter-models.json"))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_BASE", raising=False)
    monkeypatch.delenv("OPENROUTER_MANAGEMENT_KEY_FILE", raising=False)
    # Tests pin model ids and scores: run them on a frozen map, not the shipped (re-seeded) one.
    config = json.loads(TEMPLATE.read_text())
    config.update(json.loads((ROOT / "tests" / "capability_map.json").read_text()))
    (base / "default-config.json").write_text(json.dumps(config))
    monkeypatch.setenv("ORCHESTRATOR_DEFAULT_CONFIG", str(base / "default-config.json"))
    return base


@pytest.fixture
def project(tmp_path, monkeypatch):
    """Empty project directory used as CLAUDE_PROJECT_DIR."""
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    (tmp_path / ".claude").mkdir()
    return tmp_path


@pytest.fixture
def repo(project, monkeypatch, tmp_path_factory):
    """A git project with a fake Codex CLI (``FAKE_CODEX=ok|limit|logged_out|unsupported|say|big``; ``FAKE_SLEEP`` delays it).

    Review requests get ``FAKE_REVIEW_OUT`` (default: no findings) unless the run is limited or unsupported.
    """
    subprocess.run(["git", "init", "-q"], cwd=project, check=True)
    bin_dir = tmp_path_factory.mktemp("bin")
    codex = bin_dir / "codex"
    codex.write_text('#!/bin/sh\nprompt=$(cat)\nif [ "$FAKE_CODEX" = limit ]; then echo "You have hit your usage limit" >&2; exit 1; fi\n'
                     'if [ "$FAKE_CODEX" = logged_out ]; then echo "Error: not logged in" >&2; exit 1; fi\n'
                     'if [ "$FAKE_CODEX" = unsupported ]; then echo "The \'gpt-x\' model is not supported when using Codex '
                     'with a ChatGPT account." >&2; exit 1; fi\n'
                     'case "$prompt" in *"Reply with only this JSON"*) out="${FAKE_REVIEW_OUT:-}"; '
                     '[ -n "$out" ] || out=\'{"findings": []}\'; printf \'%s\\n\' "$out"; exit 0;; esac\n'
                     'case "$*" in *"--sandbox read-only"*) [ "$FAKE_CODEX" = say ] || [ "$FAKE_CODEX" = big ] || '
                     '{ echo "codex read-only"; exit 0; };; esac\n'
                     'if [ "$FAKE_CODEX" = say ]; then printf \'%s\\n\' "$FAKE_CODEX_OUT"; exit 0; fi\n'
                     'if [ "$FAKE_CODEX" = big ]; then head -c 1000000 /dev/zero | tr \'\\0\' x; exit 0; fi\n'
                     'sleep "${FAKE_SLEEP:-0}"\necho "changed app.py" > app.py\necho "codex done"\n')
    codex.chmod(0o755)
    monkeypatch.setenv("CODEX_BIN", str(codex))
    return project


@pytest.fixture
def write_config(project):
    def write(data):
        path = project / ".claude" / "orchestrator.config.json"
        path.write_text(json.dumps(data) if isinstance(data, dict) else data)
        return path
    return write


class FakeOpenRouter:
    """Local stand-in for the OpenRouter API; edit ``key_data``, ``models`` and ``chat_*`` per test.

    ``/chat/completions`` answers ``chat_status`` with ``chat_body`` (a dict, or raw text)
    after ``chat_delay`` seconds and records each request in ``chat_requests``.
    """

    def __init__(self):
        self.key_data = {"usage_daily": 0, "usage_weekly": 0, "usage_monthly": 0,
                         "limit": None, "limit_remaining": None, "limit_reset": None}
        self.models = []
        self.credits_data = {"total_credits": 100.0, "total_usage": 23.38}
        self.credits_status = 200  # set to 429 to simulate rate limiting
        self.management_key = "sk-or-v1-mgmt-secret"  # /credits accepts only this key
        self.chat_status = 200
        self.chat_body = self.answer('{"route": "standard", "reason": "fake"}')
        self.chat_delay = 0
        self.chat_requests = []
        # ``/decisions`` (typed questions) answers ``decisions_body`` with ``decisions_status``.
        self.decisions_status = 200
        self.decisions_body = {"model": "fake", "answers": {}, "usage": {}}
        self.decisions_requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if self.path == "/decisions":
                    outer.decisions_requests.append({"path": self.path, "headers": dict(self.headers),
                                                     "body": raw.decode()})
                    return self._send(outer.decisions_status, outer.decisions_body)
                outer.chat_requests.append({"path": self.path, "headers": dict(self.headers),
                                            "body": raw.decode()})
                if self.path != "/chat/completions":
                    return self._send(404, {})
                time.sleep(outer.chat_delay)
                self._send(outer.chat_status, outer.chat_body)

            def do_GET(self):
                if self.path == "/key":
                    if not self.headers.get("Authorization", "").startswith("Bearer "):
                        return self._send(401, {"error": "unauthorized"})
                    return self._send(200, {"data": outer.key_data})
                if self.path == "/models?output_modalities=text,decisions":  # plain /models omits Jev
                    return self._send(200, {"data": outer.models})
                if self.path == "/redirect":  # elsewhere: a redirect must not resend the key there
                    self.send_response(302)
                    self.send_header("Location", "http://127.0.0.1:9/elsewhere")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if self.path == "/credits":
                    if self.headers.get("Authorization") != f"Bearer {outer.management_key}":
                        return self._send(403, {"error": "Only management keys can perform this operation"})
                    if outer.credits_status != 200:
                        return self._send(outer.credits_status, {"error": "rate limited"})
                    return self._send(200, {"data": outer.credits_data})
                self._send(404, {})

            def _send(self, code, body):
                raw = (body if isinstance(body, str) else json.dumps(body)).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @staticmethod
    def answer(content: str) -> dict:
        """A chat completion whose message content is ``content``."""
        return {"choices": [{"message": {"role": "assistant", "content": content}}]}


@pytest.fixture
def fake_openrouter(monkeypatch):
    fake = FakeOpenRouter()
    monkeypatch.setenv("OPENROUTER_API_BASE", fake.base)
    yield fake
    fake.server.shutdown()
    fake.server.server_close()
