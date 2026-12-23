"""Tests for the step record (engine/step_record.py, docs/developer-guide/step-record.md).

Mock provider only: every response is canned, nothing leaves the machine.
All names, plans and criteria here are made up.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import jsonschema
import pytest
import yaml

from engine.config import AgentConfig, ArbiterConfig, ConfigError, EngineConfig, parse_config
from engine.events import NullEmitter
from engine.execution.providers.mock import MockExecutionProvider
from engine.execution.provider import ExecutionTask
from engine.phases import PipelineError, run_pipeline
from engine.run import run_phase1
from engine.step_record import (
    SCHEMA_PATH,
    StepRecorder,
    criteria_instructions,
    mint_run_id,
    step_id,
    validate_run_id,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
EXAMPLE_CONFIG = PROJECT_ROOT / "deliberator.example.yml"
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _config(
    tmp_path: Path,
    *,
    mode: str = "cooperative",
    rounds: int = 1,
    arbiter: bool = False,
    agents: list[AgentConfig] | None = None,
    **extra: object,
) -> EngineConfig:
    tmp_path.mkdir(parents=True, exist_ok=True)
    target = tmp_path / "plan.md"
    target.write_text("# Widget launch plan\nShip the widget on Tuesday.\n", encoding="utf-8")
    grounding = tmp_path / "grounding.md"
    grounding.write_text("Prefer plans a stranger could follow.\n", encoding="utf-8")
    if agents is None:
        roles = ("red", "blue") if mode == "red-blue" else (None, None)
        agents = [
            AgentConfig(name="alice", prompt="You are alice.", role=roles[0]),
            AgentConfig(name="bob", prompt="You are bob.", role=roles[1]),
        ]
    return EngineConfig(
        mode=mode,
        target_files=[target.resolve()],
        output=(tmp_path / "out").resolve(),
        agents=agents,
        iterations=1,
        rounds=rounds,
        stagnation="ignore",
        arbiter=(
            ArbiterConfig(
                name="judge",
                prompt="You are the judge.",
                grounding=grounding.resolve(),
                trigger="always",
            )
            if arbiter
            else None
        ),
        **extra,
    )


def _blocks(task: ExecutionTask) -> str:
    """A canned answer carrying CITES and CRITERIA blocks, by phase."""
    agent = task.metadata["agent_name"]
    phase = task.metadata["phase"]
    lines = [f"{phase} by {agent}", "### Disputed Risks", "**[R-1]:** example risk", ""]
    lines += ["<<<CITES_BEGIN>>>", "- plan.md#launch", "<<<CITES_END>>>", ""]
    lines.append("<<<CRITERIA_BEGIN>>>")
    if phase == "review" and agent == "alice":
        lines.append("- alice-K1 must: The plan names a launch owner. [cites: plan.md#launch]")
        lines.append("- alice-K1 status: required")  # ignored: reviews cannot set a status
    if phase == "review" and agent == "bob":
        lines.append("- bob-K1 must_not: The plan depends on one supplier.")
    if phase == "cross-review" and agent.startswith("bob"):
        lines.append("- alice-K1 support: clear")
        lines.append("- bob-K1 support")
    if phase == "cross-review" and agent.startswith("alice"):
        lines.append("- bob-K1 dispute: not checkable")
    if phase == "revision" and agent == "bob":
        lines.append("- bob-K1 must_not: The plan depends on a single supplier for parts.")
    if phase == "synthesis":
        lines.append("- alice-K1 status: required")
        lines.append("- bob-K1 status: optional")
    if phase == "arbitration":
        lines.append("- bob-K1 status: contested")
    lines.append("<<<CRITERIA_END>>>")
    return "\n".join(lines) + "\n"


def _run(config: EngineConfig, provider: MockExecutionProvider, **kw: object):
    return asyncio.run(
        run_pipeline(config, provider, NullEmitter(), config_path=EXAMPLE_CONFIG, **kw)
    )


def _load(path: Path) -> dict:
    record = json.loads(path.read_text(encoding="utf-8"))
    jsonschema.validate(record, SCHEMA)
    return record


def _without_timing(record: dict) -> dict:
    return {k: v for k, v in record.items() if k != "timing"}


# ---------------------------------------------------------------------------
# Ids
# ---------------------------------------------------------------------------


class TestIds:
    def test_minted_run_id_is_valid(self) -> None:
        assert validate_run_id(mint_run_id()).startswith("dlb-")

    @pytest.mark.parametrize("bad", ["", "   ", "a/b", "a\\b", "../x", "-x", "a b"])
    def test_bad_run_ids_are_refused(self, bad: str) -> None:
        with pytest.raises(ValueError):
            validate_run_id(bad)

    def test_step_ids_come_from_position_only(self) -> None:
        assert step_id("run", "review", round_num=1, agent="a") == "run/r1/review/a"
        assert (
            step_id("run", "cross-review", round_num=2, iteration=1, agent="a", target="b")
            == "run/r2/cross-review/i1/a/b"
        )
        assert step_id("run", "synthesis", round_num=1, agent="synthesizer") == "run/r1/synthesis"
        assert step_id("run", "arbitration", agent="judge", final=True) == "run/arbitration/final"
        assert step_id("run", "arbitration", round_num=1, agent="judge") == "run/r1/arbitration"
        assert step_id("run", "cross-round-synthesis") == "run/cross-round-synthesis"


# ---------------------------------------------------------------------------
# The record a default run writes
# ---------------------------------------------------------------------------


class TestDefaultRun:
    def test_record_is_written_and_valid(self, tmp_path: Path) -> None:
        result = _run(_config(tmp_path), MockExecutionProvider(), run_id="dlb-test-1")
        assert result.step_record_path == (tmp_path / "out" / "step-record.json").resolve()
        assert result.run_id == "dlb-test-1"
        record = _load(result.step_record_path)
        assert record["run_id"] == "dlb-test-1"
        assert record["mode"] == "cooperative"
        assert record["game_form"] == "gnep"
        assert record["outcome"]["status"] == "completed"
        assert record["outcome"]["final_step"] == "dlb-test-1/r1/synthesis"
        assert record["criteria"] == []
        # 2 reviews, 2 cross-reviews, 2 revisions, 2 disputes, 1 synthesis
        assert [s["phase"] for s in record["steps"]].count("cross-review") == 2
        assert len(record["steps"]) == 9
        assert all(s["status"] == "ok" for s in record["steps"])

    def test_record_is_not_in_written_files(self, tmp_path: Path) -> None:
        result = _run(_config(tmp_path), MockExecutionProvider())
        assert result.step_record_path not in result.written_files

    def test_output_hashes_match_files(self, tmp_path: Path) -> None:
        import hashlib

        result = _run(_config(tmp_path), MockExecutionProvider())
        record = _load(result.step_record_path)
        root = tmp_path / "out"
        for step in record["steps"]:
            data = (root / step["output"]["path"]).read_bytes()
            assert step["output"]["sha256"] == hashlib.sha256(data).hexdigest()
            assert step["output"]["bytes"] == len(data)

    def test_responds_to_follows_what_was_inlined(self, tmp_path: Path) -> None:
        result = _run(_config(tmp_path), MockExecutionProvider(), run_id="r")
        steps = {s["id"]: s for s in _load(result.step_record_path)["steps"]}
        assert steps["r/r1/review/alice"]["responds_to"] == []
        assert set(steps["r/r1/cross-review/i1/alice/bob"]["responds_to"]) == {
            "r/r1/review/alice",
            "r/r1/review/bob",
        }
        # Inlined files, plus any earlier output the template names by path.
        assert set(steps["r/r1/revision/i1/alice"]["responds_to"]) >= {
            "r/r1/review/alice",
            "r/r1/cross-review/i1/alice/bob",
            "r/r1/cross-review/i1/bob/alice",
        }
        assert set(steps["r/r1/disputes/bob"]["responds_to"]) >= {
            "r/r1/revision/i1/alice",
            "r/r1/revision/i1/bob",
        }
        assert len(steps["r/r1/synthesis"]["responds_to"]) == 8

    def test_agents_are_seats_with_provider_and_model(self, tmp_path: Path) -> None:
        agents = [
            AgentConfig(name="alice", prompt="a", agent_model="model-x"),
            AgentConfig(name="bob", prompt="b", agent_model="model-x"),
        ]
        result = _run(_config(tmp_path, agents=agents, arbiter=True), MockExecutionProvider())
        record = _load(result.step_record_path)
        by_id = {a["id"]: a for a in record["agents"]}
        assert by_id["alice"]["model"] == by_id["bob"]["model"] == "model-x"
        assert by_id["alice"]["provider"] == "mock"
        assert by_id["synthesizer"]["role"] == "synthesizer"
        assert by_id["judge"]["role"] == "arbiter"
        assert {d["path"].split("/")[-1] for d in by_id["judge"]["docs"]} == {"grounding.md"}

    def test_steps_carry_the_model_actually_dispatched(self, tmp_path: Path) -> None:
        # A cross-review runs on the reviewer's model; the record must say so.
        agents = [
            AgentConfig(name="alice", prompt="a", agent_model="model-x"),
            AgentConfig(name="bob", prompt="b"),
        ]
        provider = MockExecutionProvider()
        result = _run(_config(tmp_path, agents=agents), provider, model="model-run")
        steps = {s["id"].split("/", 1)[1]: s for s in _load(result.step_record_path)["steps"]}
        assert steps["r1/review/alice"]["model"] == "model-x"
        assert steps["r1/review/bob"]["model"] == "model-run"
        assert steps["r1/cross-review/i1/alice/bob"]["model"] == "model-x"
        assert steps["r1/cross-review/i1/bob/alice"]["model"] == "model-run"
        dispatched = {
            c.metadata["agent_name"]: c.metadata["model"]
            for c in provider.calls
            if c.metadata.get("phase") == "cross-review"
        }
        assert dispatched == {"alice→bob": "model-x", "bob→alice": "model-run"}

    def test_no_absolute_paths_in_record(self, tmp_path: Path) -> None:
        result = _run(_config(tmp_path), MockExecutionProvider())
        text = result.step_record_path.read_text(encoding="utf-8")
        assert str(tmp_path) not in text
        assert str(Path.home()) not in text
        record = json.loads(text)
        assert record["subject"]["files"][0]["path"] == "<external>/plan.md"

    def test_same_run_id_gives_the_same_record(self, tmp_path: Path) -> None:
        import shutil

        config = _config(tmp_path, arbiter=True)
        first = _load(_run(config, MockExecutionProvider(), run_id="same").step_record_path)
        shutil.rmtree(tmp_path / "out")
        second = _load(_run(config, MockExecutionProvider(), run_id="same").step_record_path)
        assert _without_timing(first) == _without_timing(second)

    def test_bad_run_id_stops_before_any_dispatch(self, tmp_path: Path) -> None:
        provider = MockExecutionProvider()
        with pytest.raises(ValueError):
            _run(_config(tmp_path), provider, run_id="a/b")
        assert provider.calls == []

    def test_subject_ref_is_copied(self, tmp_path: Path) -> None:
        ref = {"namespace": "example", "id": "widget-plan", "version": "3"}
        result = _run(_config(tmp_path), MockExecutionProvider(), subject_ref=ref)
        assert _load(result.step_record_path)["subject"]["ref"] == ref

    def test_subject_ref_rejects_unknown_fields(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError):
            _run(_config(tmp_path), MockExecutionProvider(), subject_ref={"colour": "x"})

    def test_turned_off(self, tmp_path: Path) -> None:
        result = _run(_config(tmp_path, step_record=False), MockExecutionProvider())
        assert result.step_record_path is None
        assert not (tmp_path / "out" / "step-record.json").exists()


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------


class TestPrompts:
    def _prompts(self, tmp_path: Path, **extra: object) -> list[str]:
        provider = MockExecutionProvider()
        _run(_config(tmp_path, arbiter=True, **extra), provider, run_id="p")
        return sorted(c.prompt for c in provider.calls)

    def test_default_prompts_are_unchanged_by_the_record(self, tmp_path: Path) -> None:
        on = self._prompts(tmp_path / "on")
        off = self._prompts(tmp_path / "off", step_record=False)
        # Same prompts apart from the tmp folder name each was run in.
        assert [p.replace(str(tmp_path / "on"), "X") for p in on] == [
            p.replace(str(tmp_path / "off"), "X") for p in off
        ]
        assert not any("CRITERIA_BEGIN" in p for p in on)

    def test_criteria_flag_adds_blocks_to_every_prompt(self, tmp_path: Path) -> None:
        prompts = self._prompts(tmp_path, step_record_criteria=True)
        assert prompts and all("<<<CRITERIA_BEGIN>>>" in p for p in prompts)
        assert all("<<<CITES_BEGIN>>>" in p for p in prompts)

    def test_only_synthesis_and_arbitration_are_asked_for_status(self) -> None:
        assert "status:" not in criteria_instructions("review", "alice")
        assert "status:" in criteria_instructions("synthesis", "synthesizer")
        assert "status:" in criteria_instructions("arbitration", "judge")
        assert '"alice-"' in criteria_instructions("review", "alice")


# ---------------------------------------------------------------------------
# Criteria and citations
# ---------------------------------------------------------------------------


class TestCriteria:
    def _record(self, tmp_path: Path, **kw: object) -> dict:
        config = _config(tmp_path, arbiter=True, step_record_criteria=True, **kw)
        result = _run(config, MockExecutionProvider(response_fn=_blocks), run_id="c")
        return _load(result.step_record_path)

    def test_cites_are_read_from_the_block(self, tmp_path: Path) -> None:
        record = self._record(tmp_path)
        assert all(s["cites"] == ["plan.md#launch"] for s in record["steps"])

    def test_criteria_support_dispute_and_status(self, tmp_path: Path) -> None:
        record = self._record(tmp_path)
        by_key = {(c["criterion_id"], c["text"]): c for c in record["criteria"]}
        k1 = by_key[("alice-K1", "The plan names a launch owner.")]
        assert k1["kind"] == "must"
        assert k1["cites"] == ["plan.md#launch"]
        assert k1["added_by"] == "alice"
        assert k1["added_in"] == "c/r1/review/alice"
        assert k1["supported_by"] == ["c/r1/cross-review/i1/bob/alice"]
        assert k1["status"] == "required"
        assert k1["status_from"] == "c/r1/synthesis"

    def test_rewording_supersedes_and_arbitration_outranks_synthesis(
        self, tmp_path: Path
    ) -> None:
        record = self._record(tmp_path)
        old, new = [c for c in record["criteria"] if c["criterion_id"] == "bob-K1"]
        assert old["kind"] == new["kind"] == "must_not"
        assert new["supersedes"] == old["text_sha256"]
        assert new["added_in"] == "c/r1/revision/i1/bob"
        # Support and dispute before the rewording stay with the old wording.
        assert old["supported_by"] == ["c/r1/cross-review/i1/bob/alice"]
        assert old["disputed_by"] == ["c/r1/cross-review/i1/alice/bob"]
        assert old["status"] is None
        # Synthesis said optional, the arbiter said contested: the arbiter's word stands.
        assert new["status"] == "contested"
        assert new["status_from"] == "c/arbitration/final"

    def test_status_from_a_review_is_ignored_and_noted(self, tmp_path: Path) -> None:
        record = self._record(tmp_path)
        assert any("status from a review step ignored" in w for w in record["warnings"])

    def test_without_blocks_criteria_are_empty(self, tmp_path: Path) -> None:
        result = _run(_config(tmp_path), MockExecutionProvider())
        assert _load(result.step_record_path)["criteria"] == []

    def test_recorder_counts_a_repeated_proposal_as_support(self, tmp_path: Path) -> None:
        out = tmp_path / "o"
        out.mkdir()
        rec = StepRecorder(
            root=out,
            base_dir=tmp_path,
            mode="cooperative",
            run_id="u",
            subject_ref=None,
            config_summary={"iterations": 1, "rounds": 1},
            subject_files=[],
            engine_version="0",
        )
        for agent in ("alice", "bob"):
            path = out / f"{agent}.md"
            path.write_text(
                "<<<CRITERIA_BEGIN>>>\n- shared-K1 must: Same words.\n"
                "- nobody-K9 support\n- not a criteria line\n<<<CRITERIA_END>>>\n",
                encoding="utf-8",
            )
            rec.record(phase="review", agent=agent, round_num=1, prompt="p", output_path=path)
        (criterion,) = rec.to_json(
            status="completed", termination_reason=None, rounds_completed=1, arbitration_ran=False
        )["criteria"]
        assert criterion["added_by"] == "alice"
        assert criterion["supported_by"] == ["u/r1/review/bob"]
        assert any("unknown criterion nobody-K9" in w for w in rec.warnings)
        assert any("unreadable criteria line" in w for w in rec.warnings)


# ---------------------------------------------------------------------------
# Rounds, arbitration, failure
# ---------------------------------------------------------------------------


class TestRounds:
    def test_round_one_paths_follow_the_move(self, tmp_path: Path) -> None:
        config = _config(tmp_path, mode="red-blue", rounds=2, arbiter=True)
        result = _run(config, MockExecutionProvider(response_fn=_blocks), run_id="m")
        record = _load(result.step_record_path)
        steps = {s["id"]: s for s in record["steps"]}
        assert steps["m/r1/review/alice"]["output"]["path"] == "round-1/alice/review.md"
        assert steps["m/r2/review/alice"]["output"]["path"] == "round-2/alice/review.md"
        assert steps["m/cross-round-synthesis"]["output"]["path"] == "summary/final.md"
        assert set(steps["m/cross-round-synthesis"]["responds_to"]) == {
            "m/r1/synthesis",
            "m/r2/synthesis",
        }
        assert steps["m/arbitration/final"]["responds_to"][0] == "m/cross-round-synthesis"
        for step in record["steps"]:
            assert (tmp_path / "out" / step["output"]["path"]).exists()
        assert record["outcome"]["rounds_completed"] == 2

    def test_record_shows_round_two_given_its_own_files(self, tmp_path: Path) -> None:
        # Round 2's disputes and synthesis are given round 2's files.
        config = _config(tmp_path, mode="red-blue", rounds=2)
        result = _run(config, MockExecutionProvider(response_fn=_blocks), run_id="b")
        steps = {s["id"]: s for s in _load(result.step_record_path)["steps"]}
        disputes = steps["b/r2/disputes/alice"]["responds_to"]
        assert "b/r2/revision/i1/alice" in disputes
        assert not any(r.startswith("b/r1/") for r in disputes)
        synthesis = steps["b/r2/synthesis"]["responds_to"]
        assert "b/r2/review/alice" in synthesis
        assert not any(r.startswith("b/r1/") for r in synthesis)

    def test_round_two_reviews_respond_to_round_one_synthesis(self, tmp_path: Path) -> None:
        config = _config(tmp_path, mode="red-blue", rounds=2)
        result = _run(config, MockExecutionProvider(response_fn=_blocks), run_id="p")
        steps = {s["id"]: s for s in _load(result.step_record_path)["steps"]}
        assert "p/r1/synthesis" in steps["p/r2/review/alice"]["responds_to"]
        assert steps["p/r1/review/alice"]["responds_to"] == []

    def test_inter_round_arbitration_is_recorded(self, tmp_path: Path) -> None:
        grounding = tmp_path / "grounding.md"
        config = _config(tmp_path, mode="red-blue", rounds=2).model_copy(
            update={
                "arbiter": ArbiterConfig(
                    name="judge",
                    prompt="judge",
                    grounding=grounding.resolve(),
                    trigger="always",
                    timing="inter-round",
                )
            }
        )
        grounding.write_text("Rules.\n", encoding="utf-8")
        result = _run(config, MockExecutionProvider(response_fn=_blocks), run_id="i")
        steps = {s["id"]: s for s in _load(result.step_record_path)["steps"]}
        arb = steps["i/r1/arbitration"]
        assert arb["responds_to"][0] == "i/r1/synthesis"
        assert arb["output"]["path"] == "round-1/arbitration/resolution.md"
        assert "i/r1/arbitration" in steps["i/cross-round-synthesis"]["responds_to"]

    def test_failed_run_still_writes_the_record(self, tmp_path: Path) -> None:
        provider = MockExecutionProvider(fail_for_agents={"alice", "bob"})
        with pytest.raises(PipelineError):
            _run(_config(tmp_path), provider, run_id="f")
        record = _load(tmp_path / "out" / "step-record.json")
        assert record["outcome"]["status"] == "failed"
        assert "PipelineError" in record["outcome"]["error"]
        assert [s["status"] for s in record["steps"]] == ["failed", "failed"]
        assert all(s["output"] is None for s in record["steps"])

    def test_one_failed_seat_is_recorded_and_the_rest_continue(self, tmp_path: Path) -> None:
        agents = [AgentConfig(name=n, prompt=n) for n in ("alice", "bob", "carol")]
        provider = MockExecutionProvider(fail_for_agents={"carol"})
        result = _run(_config(tmp_path, agents=agents), provider, run_id="n")
        steps = {s["id"]: s for s in _load(result.step_record_path)["steps"]}
        assert steps["n/r1/review/carol"]["status"] == "failed"
        assert steps["n/r1/review/carol"]["error"]
        assert "n/r1/cross-review/i1/alice/carol" not in steps


# ---------------------------------------------------------------------------
# Single-phase path and config keys
# ---------------------------------------------------------------------------


class TestPhaseOneAndConfig:
    def test_review_only_run_writes_review_steps(self, tmp_path: Path) -> None:
        config = _config(tmp_path)
        asyncio.run(
            run_phase1(
                config,
                MockExecutionProvider(),
                NullEmitter(),
                config_path=EXAMPLE_CONFIG,
                run_id="p1",
            )
        )
        record = _load(tmp_path / "out" / "step-record.json")
        assert [s["id"] for s in record["steps"]] == ["p1/r1/review/alice", "p1/r1/review/bob"]
        assert record["outcome"]["status"] == "completed"

    def _yaml(self, tmp_path: Path, extra: dict) -> Path:
        (tmp_path / "target.md").write_text("# Target\n", encoding="utf-8")
        data = {
            "mode": "cooperative",
            "target": "target.md",
            "output": "out/",
            "agents": [{"name": "a", "prompt": "A."}, {"name": "b", "prompt": "B."}],
            **extra,
        }
        path = tmp_path / "deliberator.yml"
        path.write_text(yaml.dump(data), encoding="utf-8")
        return path

    def test_config_defaults(self, tmp_path: Path) -> None:
        config = parse_config(self._yaml(tmp_path, {}))
        assert config.step_record is True
        assert config.step_record_criteria is False

    def test_config_keys_parse(self, tmp_path: Path) -> None:
        config = parse_config(
            self._yaml(tmp_path, {"step_record": False, "step_record_criteria": True})
        )
        assert config.step_record is False
        assert config.step_record_criteria is True

    @pytest.mark.parametrize("key", ["step_record", "step_record_criteria"])
    def test_config_keys_must_be_booleans(self, tmp_path: Path, key: str) -> None:
        with pytest.raises(ConfigError):
            parse_config(self._yaml(tmp_path, {key: "yes"}))
