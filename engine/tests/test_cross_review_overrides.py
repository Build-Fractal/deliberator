"""Per-agent provider, model and timeout overrides reach every phase.

Cross-review dispatches are named ``reviewer→reviewed``; the reviewer's
overrides must still apply to them. Mock provider only; content made up.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.config import AgentConfig, EngineConfig
from engine.events import NullEmitter
from engine.execution.providers.mock import MockExecutionProvider
from engine.phases import run_pipeline

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
EXAMPLE_CONFIG = PROJECT_ROOT / "deliberator.example.yml"


def _run(tmp_path: Path, agents: list[AgentConfig]) -> MockExecutionProvider:
    target = tmp_path / "plan.md"
    target.write_text("# Widget launch plan\n", encoding="utf-8")
    config = EngineConfig(
        mode="cooperative",
        target_files=[target.resolve()],
        output=(tmp_path / "out").resolve(),
        agents=agents,
        iterations=1,
        rounds=1,
    )
    provider = MockExecutionProvider()
    asyncio.run(
        run_pipeline(
            config, provider, NullEmitter(), model="model-run", config_path=EXAMPLE_CONFIG
        )
    )
    return provider


def _call(provider: MockExecutionProvider, phase: str, name: str):
    (call,) = [
        c
        for c in provider.calls
        if c.metadata.get("phase") == phase and c.metadata.get("agent_name") == name
    ]
    return call


def test_cross_review_uses_the_reviewers_model(tmp_path: Path) -> None:
    provider = _run(
        tmp_path,
        [
            AgentConfig(name="alice", prompt="You are alice.", agent_model="model-x"),
            AgentConfig(name="bob", prompt="You are bob."),
        ],
    )
    assert _call(provider, "review", "alice").metadata["model"] == "model-x"
    assert _call(provider, "cross-review", "alice→bob").metadata["model"] == "model-x"
    assert _call(provider, "cross-review", "bob→alice").metadata["model"] == "model-run"


def test_cross_review_uses_the_reviewers_provider(tmp_path: Path) -> None:
    # alice's provider override resolves to a separate mock instance, so
    # none of alice's dispatches may reach the run's default provider.
    provider = _run(
        tmp_path,
        [
            AgentConfig(name="alice", prompt="You are alice.", provider="mock"),
            AgentConfig(name="bob", prompt="You are bob."),
        ],
    )
    names = {c.metadata.get("agent_name") for c in provider.calls}
    assert "alice" not in names
    assert "alice→bob" not in names
    assert "bob→alice" in names


def test_agent_timeout_reaches_every_phase_of_the_round(tmp_path: Path) -> None:
    provider = _run(
        tmp_path,
        [
            AgentConfig(name="alice", prompt="You are alice.", timeout=77),
            AgentConfig(name="bob", prompt="You are bob."),
        ],
    )
    for phase, name in (
        ("review", "alice"),
        ("cross-review", "alice→bob"),
        ("revision", "alice"),
        ("disputes", "alice"),
    ):
        assert _call(provider, phase, name).metadata.get("timeout") == 77, phase
    assert "timeout" not in _call(provider, "review", "bob").metadata
    assert "timeout" not in _call(provider, "cross-review", "bob→alice").metadata
