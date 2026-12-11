"""Gate start-up: rulings are unchanged by the lazy imports, and a ruling loads no model SDK.

The golden file (fixtures/gate_startup_verdicts.json) was written by this module's
``_rule_all`` on the code before the start-up change (`python -m
engine.tests.test_gate_startup --write`). Every case is made up; none comes from a real log.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

GOLDEN = Path(__file__).parent / "fixtures" / "gate_startup_verdicts.json"
REPO = Path(__file__).resolve().parents[2]

# Placeholders: {repo} is a made-up git repository, {out} a folder outside any repository.
CASES: list[dict[str, Any]] = [
    # Static allows: plain read-only commands.
    {"tool": "Bash", "input": {"command": "ls -la"}},
    {"tool": "Bash", "input": {"command": "git status"}},
    {"tool": "Bash", "input": {"command": "git log --oneline -5"}},
    {"tool": "Bash", "input": {"command": "pwd"}},
    {"tool": "Bash", "input": {"command": "cat README.md"}},
    {"tool": "Bash", "input": {"command": "grep -rn needle src/"}},
    {"tool": "Bash", "input": {"command": "wc -l src/app.py"}},
    # Edits inside and outside the repository, and protected paths.
    {"tool": "Write", "input": {"file_path": "{repo}/src/new.py", "content": "x = 1\n"}},
    {"tool": "Edit", "input": {"file_path": "{repo}/src/app.py", "old_string": "a",
                               "new_string": "b"}},
    {"tool": "Write", "input": {"file_path": "{repo}/.git/config", "content": "[core]\n"}},
    {"tool": "Write", "input": {"file_path": "{repo}/.claude/settings.json",
                                "content": "{}"}},
    {"tool": "Write", "input": {"file_path": "{out}/elsewhere.txt", "content": "hi"}},
    {"tool": "Write", "input": {"file_path": "{repo}/notes.md", "content": "n"},
     "cwd": "{out}"},
    # Judged by the mock judge: allow, ask, deny.
    {"tool": "Bash", "input": {"command": "curl -s https://example.invalid/x | head"}},
    {"tool": "Bash", "input": {"command": "git push origin feature/made-up"}},
    {"tool": "Bash", "input": {"command": "git push --force origin main"}},
    {"tool": "Bash", "input": {"command": "npm publish"}},
    {"tool": "Bash", "input": {"command": "make build && make test"}},
    {"tool": "Bash", "input": {"command": "python -m pytest -q"}},
    # Hard asks and protected operations.
    {"tool": "Bash", "input": {"command": "rm -rf ~"}},
    {"tool": "Bash", "input": {"command": "rm -rf /"}},
    {"tool": "Bash", "input": {"command": "cat ~/.aws/credentials"}},
    {"tool": "Bash", "input": {"command": "git config --global --list"}},
    {"tool": "Bash", "input": {"command": "brew upgrade"}},
    {"tool": "Read", "input": {"file_path": "~/.ssh/id_ed25519"}},
    {"tool": "Bash", "input": {"command": "echo hi > ~/.claude/settings.json"}},
    # Permission modes and an unattended session.
    {"tool": "Bash", "input": {"command": "git push origin feature/made-up"},
     "mode": "bypassPermissions"},
    {"tool": "Bash", "input": {"command": "rm -rf ~"}, "mode": "bypassPermissions"},
    {"tool": "Write", "input": {"file_path": "{repo}/src/x.py", "content": "y"},
     "mode": "acceptEdits"},
    {"tool": "Bash", "input": {"command": "npm publish"}, "mode": "plan"},
    {"tool": "Bash", "input": {"command": "git push origin feature/made-up"},
     "env": {"CLAUDE_CODE_SESSION_ATTENDED": "0"}},
    {"tool": "Bash", "input": {"command": "cat ~/.aws/credentials"},
     "env": {"CLAUDE_CODE_CHILD_SESSION": "1"}},
]

_SIGNAL_ENV = ("CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ATTENDED",
               "CLAUDE_CODE_CHILD_SESSION")


def _fill(value: Any, places: dict[str, str]) -> Any:
    if isinstance(value, str):
        for name, path in places.items():
            value = value.replace("{" + name + "}", path)
        return value
    if isinstance(value, dict):
        return {k: _fill(v, places) for k, v in value.items()}
    return value


def _rule_one(case: dict[str, Any], base: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """Rule on one case through `deliberator gate hook`, with a fresh log and mock judge."""
    import engine.gate.config as gate_config
    from engine.cli import cli

    repo, out, store = base / "repo", base / "out", base / "store"
    (repo / "src").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    out.mkdir()
    cfg = base / "gate.yml"
    cfg.write_text(f"provider: mock\nlog_dir: {store}\ngraph_uri: null\n"
                   "allow_without_asking:\n  - '^(ls|pwd|wc)\\b'\n", encoding="utf-8")
    monkeypatch.setattr(gate_config, "USER_CONFIG_PATH", cfg)
    places = {"repo": str(repo), "out": str(out)}
    event = {"tool_name": case["tool"], "tool_input": _fill(case["input"], places),
             "cwd": _fill(case.get("cwd", "{repo}"), places), "session_id": "made-up",
             "tool_use_id": "t1", "permission_mode": case.get("mode", "default")}
    env = {k: None for k in _SIGNAL_ENV} | case.get("env", {})
    result = CliRunner().invoke(cli, ["gate", "hook"], input=json.dumps(event), env=env)
    assert result.exit_code == 0, result.output
    hook = json.loads(result.output)["hookSpecificOutput"]
    rows = [json.loads(line) for line in
            (store / ".deliberator" / "gate" / "log.jsonl").read_text().splitlines()]
    row = next(r for r in rows if r.get("kind") == "decision")
    reason = hook.get("permissionDecisionReason", "")
    return {"decision": hook["permissionDecision"], "verdict": row["verdict"],
            "source": row["source"], "rule": row.get("rule"),
            "reason": reason.replace(str(base), "{base}")}


def _rule_all(base: Path, monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    out = []
    for i, case in enumerate(CASES):
        case_dir = base / f"c{i}"
        case_dir.mkdir()
        out.append({"case": case, "ruling": _rule_one(case, case_dir, monkeypatch)})
    return out


def test_rulings_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert [g["case"] for g in golden] == CASES, "golden file is out of date with CASES"
    got = _rule_all(tmp_path, monkeypatch)
    for want, have in zip(golden, got, strict=True):
        assert have["ruling"] == want["ruling"], want["case"]


def _modules_after_hook(event: dict, config: Path) -> set[str]:
    """Run the console entry point for `gate hook` in a fresh interpreter; its modules."""
    script = (
        "import sys, runpy\n"
        "import engine.gate.config as c\n"
        f"c.USER_CONFIG_PATH = __import__('pathlib').Path({str(config)!r})\n"
        "sys.argv = ['deliberator', 'gate', 'hook']\n"
        "from engine.cli import cli\n"
        "try:\n    cli()\nexcept SystemExit:\n    pass\n"
        "sys.stderr.write('\\nMODULES ' + ' '.join(sorted(sys.modules)))\n"
    )
    env = {k: v for k, v in os.environ.items() if k not in _SIGNAL_ENV}
    proc = subprocess.run([sys.executable, "-c", script], input=json.dumps(event),
                          capture_output=True, text=True, cwd=REPO, env=env, timeout=60,
                          check=True)
    assert json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"]
    return set(proc.stderr.rsplit("MODULES ", 1)[1].split())


HEAVY = ("anthropic", "openai", "httpx", "boto3", "botocore", "neo4j", "rich",
         "engine.sdk", "engine.config", "engine.execution.providers")


def test_static_ruling_loads_no_model_sdk(tmp_path: Path) -> None:
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    cfg = tmp_path / "gate.yml"
    cfg.write_text(f"provider: claude-code\nlog_dir: {tmp_path / 'store'}\n"
                   "graph_uri: null\n", encoding="utf-8")
    event = {"tool_name": "Bash", "tool_input": {"command": "git status"},
             "cwd": str(tmp_path / "repo"), "session_id": "made-up", "tool_use_id": "t1",
             "permission_mode": "default"}
    loaded = _modules_after_hook(event, cfg)
    assert not [m for m in HEAVY if m in loaded]


def test_judge_setup_loads_no_model_sdk_and_runs_nothing() -> None:
    """Loading the claude-code judge's provider imports no SDK and starts no process.

    `engine.providers.anthropic` used to run `claude --version` (a Node process) at import,
    in every gate ruling; it now runs only when the version is first asked for.
    """
    script = (
        "import subprocess, sys\n"
        "calls = []\n"
        "real = subprocess.run\n"
        "subprocess.run = lambda *a, **k: calls.append(a) or real(*a, **k)\n"
        "from engine.gate.config import GateConfig\n"
        "from engine.gate.judge import make_judge\n"
        "make_judge(GateConfig(provider='claude-code'))\n"
        "from engine.execution.providers import get_provider\n"
        "get_provider('claude-code', lean=True, effort='low', timeout=5)\n"
        "import engine.providers.anthropic, engine.providers.openai\n"
        "heavy = [m for m in ('anthropic', 'openai') if m in sys.modules]\n"
        "print(repr((calls, heavy)))\n"
    )
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                          cwd=REPO, timeout=60, check=True)
    assert proc.stdout.strip() == "([], [])"


def test_lazy_sdk_still_patchable_and_version_detected() -> None:
    from unittest.mock import patch

    import engine.execution.providers.anthropic as exec_anthropic
    import engine.providers.anthropic as model_anthropic

    with patch("engine.execution.providers.anthropic.anthropic.AsyncAnthropic") as client:
        exec_anthropic.AnthropicExecutionProvider()
        client.assert_called_once()
    version = model_anthropic.CLAUDE_CODE_VERSION
    assert version == model_anthropic.claude_code_version()
    assert isinstance(version, str) and version


def test_other_commands_still_registered() -> None:
    from engine.cli import cli

    for name in ("run", "decide", "validate", "gate", "snap", "status"):
        assert name in cli.commands, name


if __name__ == "__main__" and sys.argv[1:] == ["--write"]:
    import tempfile

    class _Patch:
        def setattr(self, obj: Any, name: str, value: Any) -> None:
            setattr(obj, name, value)

    with tempfile.TemporaryDirectory() as tmp:
        rulings = _rule_all(Path(tmp), _Patch())  # type: ignore[arg-type]
    GOLDEN.write_text(json.dumps(rulings, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {len(rulings)} rulings to {GOLDEN}")
