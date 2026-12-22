"""Round 2+ phases must be given their own round's files, not round 1's.

Mock provider only; all content is made up.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from engine.config import AgentConfig, EngineConfig
from engine.events import NullEmitter
from engine.execution.providers.mock import MockExecutionProvider
from engine.phases import run_pipeline

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
EXAMPLE_CONFIG = PROJECT_ROOT / "deliberator.example.yml"


def _run_two_rounds(tmp_path: Path) -> tuple[Path, MockExecutionProvider]:
    target = tmp_path / "plan.md"
    target.write_text("# Widget launch plan\n", encoding="utf-8")
    out = (tmp_path / "out").resolve()
    config = EngineConfig(
        mode="red-blue",
        target_files=[target.resolve()],
        output=out,
        agents=[
            AgentConfig(name="alice", prompt="You are alice.", role="red"),
            AgentConfig(name="bob", prompt="You are bob.", role="blue"),
        ],
        iterations=1,
        rounds=2,
        stagnation="ignore",
    )
    # Every answer keeps one dispute open, so round 2 runs.
    provider = MockExecutionProvider(
        response_fn=lambda task: (
            f"{task.metadata['phase']} by {task.metadata['agent_name']}\n"
            "### Disputed Risks\n**[R-1]:** example risk\n"
        )
    )
    asyncio.run(run_pipeline(config, provider, NullEmitter(), config_path=EXAMPLE_CONFIG))
    return out, provider


def _calls(provider: MockExecutionProvider, phase: str) -> list[str]:
    return [c.prompt for c in provider.calls if c.metadata.get("phase") == phase]


def test_round_two_disputes_are_given_round_two_revisions(tmp_path: Path) -> None:
    out, provider = _run_two_rounds(tmp_path)
    round_two = _calls(provider, "disputes")[2:]
    assert round_two
    for prompt in round_two:
        assert f"--- FILE: {out}/round-2/alice/revision.md ---" in prompt
        assert f"--- FILE: {out}/round-1/alice/revision.md ---" not in prompt


def test_round_two_synthesis_is_given_round_two_files(tmp_path: Path) -> None:
    out, provider = _run_two_rounds(tmp_path)
    prompt = _calls(provider, "synthesis")[1]
    for name in ("alice/review.md", "alice/cross-reviews/bob.md", "alice/revision.md",
                 "alice/disputes.md"):
        assert f"--- FILE: {out}/round-2/{name} ---" in prompt
        assert f"--- FILE: {out}/round-1/{name} ---" not in prompt


def test_round_two_is_given_round_one_synthesis_where_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import engine.phases as phases

    seen: list[str | None] = []
    real = phases.build_review_context

    def spy(*args, **kwargs):
        seen.append(kwargs.get("prior_synthesis_path"))
        return real(*args, **kwargs)

    monkeypatch.setattr(phases, "build_review_context", spy)
    out, _ = _run_two_rounds(tmp_path)
    round_two = [p for p in seen if p is not None]
    assert round_two
    for path in round_two:
        assert Path(path) == out / "round-1" / "summary" / "final.md"
        assert Path(path).exists()
