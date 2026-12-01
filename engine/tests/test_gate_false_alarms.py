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
