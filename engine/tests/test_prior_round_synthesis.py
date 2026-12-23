"""Round 2+ reviews must be shown the previous round's synthesis.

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
from engine.templates import build_review_context, fill_template, load_template

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
EXAMPLE_CONFIG = PROJECT_ROOT / "deliberator.example.yml"
MODES = [p.name for p in (PROJECT_ROOT / "templates").iterdir() if (p / "review.md").exists()]


def _answer(task) -> str:
    phase = task.metadata["phase"]
    text = f"{phase} by {task.metadata['agent_name']} in round {task.metadata.get('round', '?')}\n"
    if phase == "synthesis":
        text += "SYNTH-MARKER: keep the pilot to two sites.\n"
    # Keep one dispute open so round 2 runs.
    return text + "### Disputed Risks\n**[R-1]:** example risk\n"


def _run(tmp_path: Path, mode: str, rounds: int) -> tuple[Path, MockExecutionProvider]:
    target = tmp_path / "plan.md"
    target.write_text("# Widget launch plan\n", encoding="utf-8")
    out = (tmp_path / "out").resolve()
    roles = {"red-blue": ("red", "blue")}.get(mode, (None, None))
    config = EngineConfig(
        mode=mode,
        target_files=[target.resolve()],
        output=out,
        agents=[
            AgentConfig(name="alice", prompt="You are alice.", role=roles[0]),
            AgentConfig(name="bob", prompt="You are bob.", role=roles[1]),
        ],
        iterations=1,
        rounds=rounds,
        stagnation="ignore",
    )
    provider = MockExecutionProvider(response_fn=_answer)
    asyncio.run(run_pipeline(config, provider, NullEmitter(), config_path=EXAMPLE_CONFIG))
    return out, provider


def _reviews(provider: MockExecutionProvider) -> list[str]:
    return [c.prompt for c in provider.calls if c.metadata.get("phase") == "review"]


def test_round_two_reviews_see_round_one_synthesis(tmp_path: Path) -> None:
    out, provider = _run(tmp_path, "red-blue", rounds=2)
    reviews = _reviews(provider)
    assert len(reviews) == 4
    for prompt in reviews[:2]:
        assert "SYNTH-MARKER" not in prompt
    for prompt in reviews[2:]:
        assert "SYNTH-MARKER: keep the pilot to two sites." in prompt
        assert str(out / "round-1" / "summary" / "final.md") in prompt


@pytest.mark.parametrize("mode", MODES)
def test_every_mode_review_template_shows_the_section(tmp_path: Path, mode: str) -> None:
    synthesis = tmp_path / "round-1" / "summary" / "final.md"
    synthesis.parent.mkdir(parents=True)
    synthesis.write_text("SYNTH-MARKER: keep the pilot to two sites.\n", encoding="utf-8")
    config = EngineConfig(
        mode=mode,
        target_files=[],
        output=tmp_path,
        agents=[AgentConfig(name="alice", prompt="a", role="red" if mode == "red-blue" else None)],
        rounds=2,
    )
    ctx = build_review_context(
        config,
        config.agents[0],
        tmp_path,
        round=2,
        prior_synthesis_path=str(synthesis),
        prior_round_dir=str(synthesis.parent.parent),
    )
    filled = fill_template(load_template(PROJECT_ROOT / "templates", mode, "review"), ctx)
    assert "SYNTH-MARKER: keep the pilot to two sites." in filled
    assert str(synthesis) in filled


def test_round_three_reviews_see_round_two_synthesis(tmp_path: Path) -> None:
    out, provider = _run(tmp_path, "red-blue", rounds=3)
    reviews = _reviews(provider)
    assert len(reviews) == 6
    for prompt in reviews[4:]:
        assert str(out / "round-2" / "summary" / "final.md") in prompt
        assert str(out / "round-1" / "summary" / "final.md") not in prompt


def test_round_one_section_is_empty(tmp_path: Path) -> None:
    config = EngineConfig(
        mode="cooperative",
        target_files=[],
        output=tmp_path,
        agents=[AgentConfig(name="alice", prompt="a")],
    )
    ctx = build_review_context(config, config.agents[0], tmp_path)
    assert ctx.PRIOR_ROUND_SECTION == ""


def test_missing_synthesis_file_leaves_section_empty(tmp_path: Path) -> None:
    config = EngineConfig(
        mode="cooperative",
        target_files=[],
        output=tmp_path,
        agents=[AgentConfig(name="alice", prompt="a")],
        rounds=2,
    )
    ctx = build_review_context(
        config,
        config.agents[0],
        tmp_path,
        round=2,
        prior_synthesis_path=str(tmp_path / "nope" / "final.md"),
    )
    assert ctx.PRIOR_ROUND_SECTION == ""
