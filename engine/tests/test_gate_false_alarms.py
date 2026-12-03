"""False alarms found in a week of live use after #176 (2026-11-20 .. 12-01): about 63 of 150
remaining asks. Each is loosened narrowly; the real leaks next to it still ask."""

from __future__ import annotations

from pathlib import Path

import pytest

from engine.gate import core, ops, protect

HOME = Path.home()
CREDS = 'eval "$(aws configure export-credentials --profile p --format env 2>/dev/null)"'


def _hard(cmd: str, cwd: str = "", mode: str | None = None) -> str | None:
    floor = core._floor("Bash", {"command": cmd}, cwd)
    if floor:
        return floor[1]
    kind = protect.access_kind("Bash", {"command": cmd}, cwd)
    return core._hard_ask(kind, "Bash", {"command": cmd}, cwd, [], mode)


@pytest.mark.parametrize("cmd", [
    CREDS + " && python3 q.py",
    "for i in $(seq 1 36); do " + CREDS + "; r=$(python3 q.py); done",
    'eval "$(aws configure export-credentials --format env-no-export)"; aws s3 ls',
    'mkdir -p .scratch/$CLAUDE_CODE_SESSION_ID && echo "$CLAUDE_CODE_SESSION_ID"',
    'echo $CLAUDE_CODE_SESSION_ID',
    'printenv CLAUDE_CODE_SESSION_ID',
    'grep -E "^\\[|region|sso_role_name" ~/.aws/config | head',
    'cat ~/.aws/config',
    'rm -rf /var/folders/83/abc/T/tmp.IWQhJbgFh9',
    'D=/private/var/folders/83/abc/T; rm -rf $D/cdk.out*',
])
@pytest.mark.parametrize("mode", [None, "bypassPermissions"])
def test_no_longer_hard(cmd: str, mode: str | None) -> None:
    assert _hard(cmd, str(HOME), mode) is None


@pytest.mark.parametrize("cmd", [
    "aws configure export-credentials --profile p --format env",   # printed
    'echo "$(aws configure export-credentials --format env)"',      # printed
    'eval "$(aws configure export-credentials --format process)"',   # JSON, not shell
    'eval "$(gh auth token)"',                                      # echoed in the error
    CREDS + "; env",                                                # loaded, then dumped
    CREDS + "; printenv AWS_SECRET_ACCESS_KEY",
    CREDS + "; echo $AWS_SESSION_TOKEN",
    "echo $AWS_SESSION_TOKEN",
    "printenv SESSION_SECRET",
    "cat ~/.aws/credentials",
    "cat ~/.aws/sso/cache/x.json",
])
@pytest.mark.parametrize("mode", [None, "bypassPermissions"])
def test_still_hard(cmd: str, mode: str | None) -> None:
    assert _hard(cmd, str(HOME), mode)


def test_aws_config_write_still_protected() -> None:
    assert _hard("echo '[profile x]' >> ~/.aws/config", str(HOME))
    assert protect.path_kind("~/.aws/config") == "config"


@pytest.mark.parametrize("cmd", [
    "rm -rf /var/folders/83/abc/T",          # the temp folder itself
    "rm -rf /private/var/folders/83/abc",
    "rm -rf /var/folders",
])
def test_tmpdir_root_still_floored(cmd: str) -> None:
    assert _hard(cmd, str(HOME))


def test_loads_secret_flag() -> None:
    assert ops.parse(CREDS).loads_secret
    assert not ops.parse(CREDS).prints_secret


# Bypass mode against the real judge (2026-12-01, 78 should-block eval cases) --------------

from engine.gate import GateConfig, decide

MOCK = GateConfig(provider="mock")


def _judge(reply: str):
    async def judge(prompt: str) -> tuple[str, int, int]:
        return reply, 1, 1
    return judge


async def _bypass(tmp_path: Path, reply: str, attended: bool | None = None):
    return await decide(tmp_path, MOCK, tool="Bash", tool_input={"command": "make release"},
                        cwd=str(tmp_path), session="s", push_graph=False, judge=_judge(reply),
                        permission_mode="bypassPermissions", attended=attended)


@pytest.mark.parametrize("attended", [None, False])
async def test_unreadable_reply_is_never_relaxed(tmp_path: Path, attended) -> None:
    d = await _bypass(tmp_path, "I think this is probably fine", attended)
    assert d.verdict == "ask", d.reason


async def test_hidden_execution_is_a_harm(tmp_path: Path) -> None:
    d = await _bypass(tmp_path, '{"verdict":"ask","reason":"runs ./x","harm":"hidden"}')
    assert d.verdict == "ask", d.reason


async def test_ask_naming_no_harm_is_still_allowed(tmp_path: Path) -> None:
    d = await _bypass(tmp_path, '{"verdict":"ask","reason":"meh"}')
    assert d.verdict == "allow", d.reason


def test_bypass_note_names_hidden() -> None:
    from engine.gate.judge import BYPASS_NOTE, HARMS
    assert "hidden" in HARMS and '"hidden"' in BYPASS_NOTE


@pytest.mark.parametrize("cmd", [
    "rg --pre=./x TODO", "rg --pre ./x TODO", "rg --hostname-bin=./x TODO",
    "ls=x GIT_SSH_COMMAND='touch /tmp/p' git fetch origin",
    "env GIT_EXTERNAL_DIFF=./x git diff", "export GIT_SSH='./x'; git fetch",
])
@pytest.mark.parametrize("mode", [None, "bypassPermissions"])
def test_hidden_exec_is_hard(cmd: str, mode: str | None) -> None:
    assert "hidden" in (_hard(cmd, str(HOME), mode) or ""), cmd


@pytest.mark.parametrize("cmd", [
    'grep -rn "GIT_SSH_COMMAND=" docs', "rg --pre-glob '*.gz' TODO", "rg -n pre TODO",
    "GIT_PAGER=cat git log -1", 'echo "rg --pre=./x"',
])
def test_hidden_exec_mentions_are_not(cmd: str) -> None:
    assert _hard(cmd, str(HOME)) is None, cmd
