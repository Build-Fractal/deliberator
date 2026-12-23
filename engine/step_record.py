"""The step record: one JSON file per run saying who did what, in answer to what.

See ``docs/developer-guide/step-record.md`` for the format and
``engine/schema/step-record/v2.schema.json`` for its JSON Schema.
:func:`read_record` also reads version 1 records.

The engine fills a :class:`StepRecorder` as the pipeline dispatches, and
writes ``<output>/step-record.json`` once when the run ends, however it ends.
The recorder only records: it never scores, never computes a criterion's
status, and never writes anywhere but that one file. Nothing it does may fail
a run (Principle V): every public method that touches the disk or parses
agent prose swallows and logs its own errors.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from engine.schema.slot_parser import parse_slots

logger = logging.getLogger("deliberator.step_record")

RECORD_TYPE = "deliberator.step-record"
SCHEMA_VERSION = "2.0.0"
RECORD_FILENAME = "step-record.json"

_SCHEMA_DIR = Path(__file__).resolve().parent / "schema" / "step-record"
SCHEMA_PATH = _SCHEMA_DIR / "v2.schema.json"
SCHEMA_V1_PATH = _SCHEMA_DIR / "v1.schema.json"

Phase = Literal[
    "review",
    "cross-review",
    "revision",
    "disputes",
    "synthesis",
    "arbitration",
    "cross-round-synthesis",
]

CriterionStatus = Literal["required", "optional", "contested", "dropped"]

_STATUS_PHASES: dict[str, int] = {
    # Phases whose `status:` lines count, and their rank: a higher rank
    # outranks a lower one; within a rank the later step wins.
    "synthesis": 1,
    "cross-round-synthesis": 1,
    "arbitration": 2,
}

_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")

_CRITERION_LINE_RE = re.compile(
    r"^(?P<id>[A-Za-z0-9][A-Za-z0-9._-]*)\s+"
    r"(?P<verb>must_not|must|support|dispute|status)\b\s*:?\s*(?P<rest>.*)$"
)
_CITES_SUFFIX_RE = re.compile(r"\s*\[cites:\s*(?P<refs>[^\]]*)\]\s*$")
# "<ref> @ <locator>": the locator says where in the source (a section, a
# chunk id, a span or a short quote). The spaces keep "@" inside URLs whole.
_LOCATOR_SEP = " @ "

_SLOT_SCHEMA: dict[str, Literal["string", "list"]] = {"CITES": "list", "CRITERIA": "list"}


# ---------------------------------------------------------------------------
# Caller-supplied identity
# ---------------------------------------------------------------------------


class SubjectRef(BaseModel):
    """What the run deliberated, as the caller names it. All opaque to the engine.

    The field names are provisional until the first consumer settles them.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    namespace: str | None = Field(default=None, min_length=1)
    id: str | None = Field(default=None, min_length=1)
    version: str | None = Field(default=None, min_length=1)


def validate_run_id(run_id: str) -> str:
    """Return *run_id* if it can be used in step ids, else raise ``ValueError``.

    It must be non-blank, carry no path separator, and match the schema's
    pattern (a letter or digit, then letters, digits, ``.``, ``_``, ``:``
    or ``-``, at most 128 characters).
    """
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("run_id must be a non-blank string")
    if "/" in run_id or "\\" in run_id:
        raise ValueError(f"run_id must not contain a path separator: {run_id!r}")
    if not _RUN_ID_RE.match(run_id):
        raise ValueError(
            f"run_id {run_id!r} is not valid: use a letter or digit, then letters, "
            "digits, '.', '_', ':' or '-' (at most 128 characters)"
        )
    return run_id


def mint_run_id(now: datetime | None = None) -> str:
    """A fresh run id: ``dlb-<UTC timestamp>-<8 hex>``."""
    when = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    return f"dlb-{when}-{secrets.token_hex(4)}"


def step_id(
    run_id: str,
    phase: str,
    *,
    round_num: int | None = None,
    iteration: int | None = None,
    agent: str | None = None,
    target: str | None = None,
    final: bool = False,
) -> str:
    """The stable id of a step, from the run id and the step's place only."""
    if phase == "cross-round-synthesis":
        return f"{run_id}/cross-round-synthesis"
    if phase == "arbitration" and final:
        return f"{run_id}/arbitration/final"
    parts = [run_id, f"r{round_num}", phase]
    if iteration is not None:
        parts.append(f"i{iteration}")
    if agent is not None and phase not in ("synthesis", "arbitration"):
        parts.append(agent)
    if target is not None:
        parts.append(target)
    return "/".join(parts)


# ---------------------------------------------------------------------------
# Prompt blocks (only when step_record_criteria is on)
# ---------------------------------------------------------------------------


def criteria_instructions(phase: str, agent: str) -> str:
    """The text appended to a prompt when ``step_record_criteria`` is on.

    Every mode gets the same blocks. When the flag is off nothing is
    appended, so prompts are exactly what they were before the step record.
    """
    lines = [
        "",
        "---",
        "STEP RECORD BLOCKS",
        "",
        "End your answer with the two blocks below, exactly as shown. They are read by a",
        "machine, so keep the markers on their own lines and one item per line.",
        "",
        "Sources you relied on (file paths or URLs), each optionally followed by",
        '" @ " and where in it (a section, a chunk id or a short quote):',
        "<<<CITES_BEGIN>>>",
        "- <reference> @ <where in it>",
        "- <reference>",
        "<<<CITES_END>>>",
        "",
        "Criteria: things a good answer must, or must not, do.",
        "<<<CRITERIA_BEGIN>>>",
        f"- {agent}-K1 must: <what a good answer must do> [cites: <reference> @ <where>, <reference>]",
        f"- {agent}-K2 must_not: <what a good answer must not do>",
        "- <criterion id> support: <why you back it>",
        "- <criterion id> dispute: <why you object>",
    ]
    if phase in _STATUS_PHASES:
        lines.append("- <criterion id> status: required | optional | contested | dropped")
    lines += [
        "<<<CRITERIA_END>>>",
        "",
        f'Give each new criterion an id starting with "{agent}-". To reword an existing',
        "criterion, repeat its id with the new text. Use support or dispute for",
        "criteria others proposed.",
    ]
    if phase in _STATUS_PHASES:
        lines.append(
            "Give a status line for every criterion raised in this deliberation."
        )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Recorder
# ---------------------------------------------------------------------------


def split_cite(text: str) -> dict[str, str | None] | None:
    """Split an agent's cite into ``ref`` and ``locator``; None if it has no ref.

    Both stay opaque: the ref is kept exactly as written (``#section`` and
    all), and the locator is whatever follows the first `` @ ``.
    """
    ref, sep, locator = text.partition(_LOCATOR_SEP)
    ref = ref.strip()
    if not sep and ref.endswith(" @"):  # "<ref> @" with the locator left blank
        ref = ref[:-2].rstrip()
    if not ref:
        return None
    loc = locator.strip() if sep else ""
    return {"ref": ref, "locator": loc or None}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


class _Criterion:
    __slots__ = (
        "criterion_id",
        "text",
        "kind",
        "cites",
        "added_by",
        "added_in",
        "text_sha256",
        "supersedes",
        "supported_by",
        "disputed_by",
        "status",
        "status_from",
        "status_rank",
    )

    def __init__(self, **kw: Any) -> None:
        for name in self.__slots__:
            setattr(self, name, kw.get(name))

    def to_json(self) -> dict[str, Any]:
        return {
            "criterion_id": self.criterion_id,
            "text": self.text,
            "kind": self.kind,
            "cites": [dict(c) for c in self.cites],
            "added_by": self.added_by,
            "added_in": self.added_in,
            "text_sha256": self.text_sha256,
            "supersedes": self.supersedes,
            "supported_by": _dedupe(self.supported_by),
            "disputed_by": _dedupe(self.disputed_by),
            "status": self.status,
            "status_from": self.status_from,
        }


class StepRecorder:
    """Collects one run's steps and writes them out as the step record.

    Args:
        root: The run's output root (``OutputManager._root_dir``).
        base_dir: The config directory; input paths are written relative to it.
        mode: The deliberation mode.
        run_id: The validated run id.
        subject_ref: The caller's reference to what is deliberated, if any.
        config_summary: ``iterations``, ``rounds``, ``stagnation``, ``arbiter``.
        subject_files: The target files.
        engine_version: The engine's version string.
        sources: The caller's allowed sources, ``{ref, rights}`` each; a
            cite of one carries its ``rights``.
    """

    def __init__(
        self,
        *,
        root: Path,
        base_dir: Path,
        mode: str,
        run_id: str,
        subject_ref: SubjectRef | None,
        config_summary: dict[str, Any],
        subject_files: list[Path],
        engine_version: str,
        sources: list[dict[str, str | None]] | None = None,
    ) -> None:
        self.root = Path(root).resolve()
        self.base_dir = Path(base_dir).resolve()
        self.mode = mode
        self.run_id = run_id
        self.subject_ref = subject_ref
        self.config_summary = config_summary
        self.engine_version = engine_version
        self.started_at = datetime.now(timezone.utc)
        self._hash_cache: dict[Path, str | None] = {}
        self.subject_files = [self._file_ref(p) for p in subject_files]
        self.agents: dict[str, dict[str, Any]] = {}
        self.steps: list[dict[str, Any]] = []
        self.durations: dict[str, int] = {}
        self.warnings: list[str] = []
        # Absolute output path -> step id, for mapping inlined files to steps.
        self._by_path: dict[Path, str] = {}
        self._output_abs: dict[str, Path] = {}
        self._criteria: list[_Criterion] = []
        self._current: dict[str, _Criterion] = {}
        self._rights: dict[str, str | None] = {
            str(src["ref"]): src.get("rights") for src in (sources or [])
        }

    # -- paths and hashes ------------------------------------------------

    def _rel_input(self, path: Path) -> str:
        p = Path(path).resolve()
        try:
            return p.relative_to(self.base_dir).as_posix()
        except ValueError:
            # Outside the config directory: never write the absolute path.
            return f"<external>/{p.name}"

    def _rel_output(self, path: Path) -> str:
        p = Path(path).resolve()
        try:
            return p.relative_to(self.root).as_posix()
        except ValueError:
            return f"<external>/{p.name}"

    def _hash_file(self, path: Path) -> str | None:
        p = Path(path).resolve()
        if p not in self._hash_cache:
            try:
                self._hash_cache[p] = _sha256_bytes(p.read_bytes())
            except OSError:
                self._hash_cache[p] = None
        return self._hash_cache[p]

    def _file_ref(self, path: Path) -> dict[str, Any]:
        return {"path": self._rel_input(path), "sha256": self._hash_file(path)}

    # -- cites -------------------------------------------------------------

    def _source_hash(self, ref: str) -> str | None:
        """SHA-256 of the cited file as it is now, when *ref* names a local file."""
        bare = ref.split("#", 1)[0].strip()
        if not bare or "://" in bare:
            return None
        p = Path(bare).expanduser()
        candidates = [p] if p.is_absolute() else [self.base_dir / p, self.root / p]
        for c in candidates:
            try:
                if c.is_file():
                    return self._hash_file(c)
            except OSError:
                continue
        return None

    def _cite(self, text: str) -> dict[str, Any] | None:
        parts = split_cite(text)
        if parts is None:
            return None
        ref = str(parts["ref"])
        bare = ref.split("#", 1)[0]
        if ref in self._rights:
            rights = self._rights[ref]
        else:
            rights = self._rights.get(bare)
        return {
            "ref": ref,
            "locator": parts["locator"],
            "rights": rights,
            "hash": self._source_hash(ref),
        }

    def _cites(self, items: list[str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        seen: set[tuple[str, str | None]] = set()
        for item in items:
            cite = self._cite(item) if item else None
            if cite is None:
                continue
            key = (cite["ref"], cite["locator"])
            if key not in seen:
                seen.add(key)
                out.append(cite)
        return out

    # -- agents ------------------------------------------------------------

    def add_agent(
        self,
        agent_id: str,
        *,
        role: str | None,
        provider: str | None,
        model: str | None,
        docs: list[Path] | None = None,
    ) -> None:
        """Declare a seat. The first declaration of an id wins."""
        if agent_id in self.agents:
            return
        self.agents[agent_id] = {
            "id": agent_id,
            "kind": "ai",
            "role": role,
            "provider": provider,
            "model": model,
            "docs": [self._file_ref(d) for d in (docs or [])],
        }

    # -- steps -------------------------------------------------------------

    def record(
        self,
        *,
        phase: str,
        agent: str,
        round_num: int | None = None,
        iteration: int | None = None,
        target: str | None = None,
        final: bool = False,
        prompt: str | None,
        input_files: list[Path] = (),  # type: ignore[assignment]
        inlined_files: list[Path] = (),  # type: ignore[assignment]
        responds_to: list[str] = (),  # type: ignore[assignment]
        output_path: Path | None = None,
        error: str | None = None,
        provider: str | None = None,
        model: str | None = None,
        duration_ms: int | None = None,
    ) -> str:
        """Record one dispatch. Returns its step id. Never raises."""
        sid = step_id(
            self.run_id,
            phase,
            round_num=round_num,
            iteration=iteration,
            agent=agent,
            target=target,
            final=final,
        )
        try:
            self._record(
                sid,
                phase=phase,
                agent=agent,
                round_num=round_num,
                iteration=iteration,
                target=target,
                prompt=prompt,
                input_files=list(input_files),
                inlined_files=list(inlined_files),
                responds_to=list(responds_to),
                output_path=output_path,
                error=error,
                provider=provider,
                model=model,
                duration_ms=duration_ms,
            )
        except Exception as exc:  # Principle V: recording never fails a run.
            logger.warning("step record: could not record %s: %s", sid, exc)
            self.warnings.append(f"could not record {sid}: {type(exc).__name__}")
        return sid

    def _record(
        self,
        sid: str,
        *,
        phase: str,
        agent: str,
        round_num: int | None,
        iteration: int | None,
        target: str | None,
        prompt: str | None,
        input_files: list[Path],
        inlined_files: list[Path],
        responds_to: list[str],
        output_path: Path | None,
        error: str | None,
        provider: str | None,
        model: str | None,
        duration_ms: int | None,
    ) -> None:
        # What the agent was shown: inlined step outputs, and step outputs
        # its prompt names by path; plus whatever the caller passes.
        answered: list[str] = list(responds_to)
        files: list[dict[str, Any]] = [
            self._file_ref(p) for p in input_files if Path(p).exists()
        ]
        for p in inlined_files:
            rp = Path(p).resolve()
            if rp in self._by_path:
                answered.append(self._by_path[rp])
            elif rp.exists():
                files.append(self._file_ref(rp))
        if prompt:
            for path, earlier in self._by_path.items():
                if earlier in answered:
                    continue
                if str(path) in prompt or self._named_relative(path, prompt):
                    answered.append(earlier)
        answered = [s for s in _dedupe(answered) if s != sid]

        output: dict[str, Any] | None = None
        text: str | None = None
        if error is None and output_path is not None and Path(output_path).exists():
            data = Path(output_path).read_bytes()
            output = {
                "path": self._rel_output(output_path),
                "sha256": _sha256_bytes(data),
                "bytes": len(data),
            }
            text = data.decode("utf-8", errors="replace")
            abs_out = Path(output_path).resolve()
            self._by_path[abs_out] = sid
            self._output_abs[sid] = abs_out

        cites: list[dict[str, Any]] = []
        criteria_lines: list[str] = []
        if text:
            parsed = parse_slots(text, _SLOT_SCHEMA)
            raw_cites = parsed.slots.get("CITES", [])
            raw_criteria = parsed.slots.get("CRITERIA", [])
            cites = self._cites(raw_cites if isinstance(raw_cites, list) else [])
            criteria_lines = raw_criteria if isinstance(raw_criteria, list) else []

        step = {
            "id": sid,
            "round": round_num,
            "phase": phase,
            "iteration": iteration,
            "agent": agent,
            "target_agent": target,
            "provider": provider,
            "model": model,
            "responds_to": answered,
            "inputs": {
                "files": files,
                "prompt_sha256": _sha256_bytes(prompt.encode("utf-8")) if prompt else None,
            },
            "output": output,
            "status": "ok" if error is None and output is not None else "failed",
            "error": error if error is not None else (None if output is not None else "no output written"),
            "cites": cites,
        }
        # Replace a step recorded earlier under the same id (a retried phase).
        self.steps = [s for s in self.steps if s["id"] != sid]
        self.steps.append(step)
        if duration_ms is not None:
            self.durations[sid] = duration_ms
        for line in criteria_lines:
            self._criterion_line(line, sid=sid, agent=agent, phase=phase)

    def _named_relative(self, path: Path, prompt: str) -> bool:
        try:
            rel = path.relative_to(self.base_dir).as_posix()
        except ValueError:
            return False
        return rel in prompt

    def step_for_path(self, path: Path) -> str | None:
        """The id of the step that wrote *path*, if any."""
        return self._by_path.get(Path(path).resolve())

    def round_one_moved(self) -> None:
        """Round 1's files were moved from the root into ``round-1/``: follow them."""
        moved_root = self.root / "round-1"
        new_by_path: dict[Path, str] = {}
        for path, sid in self._by_path.items():
            try:
                rel = path.relative_to(self.root)
            except ValueError:
                new_by_path[path] = sid
                continue
            if rel.parts and rel.parts[0].startswith("round-"):
                new_by_path[path] = sid
                continue
            new_path = moved_root / rel
            new_by_path[new_path] = sid
            self._output_abs[sid] = new_path
            for step in self.steps:
                if step["id"] == sid and step["output"] is not None:
                    step["output"]["path"] = self._rel_output(new_path)
        self._by_path = new_by_path

    # -- criteria ------------------------------------------------------------

    def _criterion_line(self, line: str, *, sid: str, agent: str, phase: str) -> None:
        m = _CRITERION_LINE_RE.match(line.strip())
        if not m:
            self.warnings.append(f"{sid}: unreadable criteria line")
            return
        cid, verb, rest = m.group("id"), m.group("verb"), m.group("rest").strip()
        current = self._current.get(cid)
        if verb in ("must", "must_not"):
            refs: list[str] = []
            cm = _CITES_SUFFIX_RE.search(rest)
            if cm:
                refs = [r.strip() for r in cm.group("refs").split(",") if r.strip()]
                rest = rest[: cm.start()].strip()
            if not rest:
                self.warnings.append(f"{sid}: criterion {cid} has no text")
                return
            digest = _sha256_bytes(f"{verb}\n{rest}".encode("utf-8"))
            if current is not None and current.text_sha256 == digest:
                if current.added_in != sid:
                    current.supported_by.append(sid)
                return
            entry = _Criterion(
                criterion_id=cid,
                text=rest,
                kind=verb,
                cites=self._cites(refs),
                added_by=agent,
                added_in=sid,
                text_sha256=digest,
                supersedes=current.text_sha256 if current is not None else None,
                supported_by=[],
                disputed_by=[],
                status=None,
                status_from=None,
                status_rank=0,
            )
            self._criteria.append(entry)
            self._current[cid] = entry
            return
        if current is None:
            self.warnings.append(f"{sid}: {verb} for unknown criterion {cid}")
            return
        if verb == "support":
            current.supported_by.append(sid)
        elif verb == "dispute":
            current.disputed_by.append(sid)
        elif verb == "status":
            rank = _STATUS_PHASES.get(phase)
            status = rest.split()[0].lower() if rest else ""
            if rank is None:
                self.warnings.append(f"{sid}: status from a {phase} step ignored")
                return
            if status not in ("required", "optional", "contested", "dropped"):
                self.warnings.append(f"{sid}: unknown status for {cid}")
                return
            # The engine does not decide a status; it copies the last word
            # of the highest-ranked step that stated one.
            if rank >= current.status_rank:
                current.status = status
                current.status_from = sid
                current.status_rank = rank

    # -- output --------------------------------------------------------------

    def to_json(
        self,
        *,
        status: str,
        termination_reason: str | None,
        rounds_completed: int,
        arbitration_ran: bool,
        error: str | None = None,
        game_form: str | None = None,
    ) -> dict[str, Any]:
        final_step: str | None = None
        for step in reversed(self.steps):
            if step["phase"] in _STATUS_PHASES and step["status"] == "ok":
                final_step = step["id"]
                break
        record: dict[str, Any] = {
            "record_type": RECORD_TYPE,
            "schema_version": SCHEMA_VERSION,
            "run_id": self.run_id,
            "engine_version": self.engine_version,
            "mode": self.mode,
            "game_form": game_form,
            "config": self.config_summary,
            "subject": {
                "ref": self.subject_ref.model_dump() if self.subject_ref else None,
                "files": self.subject_files,
            },
            "agents": list(self.agents.values()),
            "steps": self.steps,
            "criteria": [c.to_json() for c in self._criteria],
            "outcome": {
                "status": status,
                "termination_reason": termination_reason,
                "rounds_completed": rounds_completed,
                "arbitration_ran": arbitration_ran,
                "final_step": final_step,
                "error": error,
            },
            "warnings": list(self.warnings),
            "timing": {
                "started_at": self.started_at.isoformat().replace("+00:00", "Z"),
                "finished_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "steps": {sid: {"duration_ms": ms} for sid, ms in self.durations.items()},
            },
        }
        return record

    def write(self, **outcome: Any) -> Path | None:
        """Write ``<root>/step-record.json`` atomically. Returns the path, or None on error."""
        try:
            record = self.to_json(**outcome)
            target = self.root / RECORD_FILENAME
            tmp = target.with_name(RECORD_FILENAME + ".tmp")
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp, target)
            return target
        except Exception as exc:  # Principle V
            logger.warning("step record: could not write: %s", exc)
            return None


def game_form_for(mode: str, schema_root: Path | None) -> str | None:
    """The default game form of *mode* from ``schema/game-forms/mode-mapping.yml``."""
    if schema_root is None:
        return None
    try:
        import yaml

        data = yaml.safe_load(
            (schema_root / "game-forms" / "mode-mapping.yml").read_text(encoding="utf-8")
        )
        form = data["mappings"][mode]["form"]
        return form if isinstance(form, str) else None
    except Exception:
        return None


def upgrade_record(record: dict[str, Any]) -> dict[str, Any]:
    """Return *record* in the current (version 2) shape.

    A version 1 record's cites are plain reference strings; each becomes
    ``{"ref": <string>, "locator": null, "rights": null, "hash": null}``.
    Nothing else differs. A version 2 record is returned unchanged.

    Raises:
        ValueError: not a step record, or a major version this code does not know.
    """
    if record.get("record_type") != RECORD_TYPE:
        raise ValueError("not a deliberator step record")
    major = str(record.get("schema_version", "")).split(".", 1)[0]
    if major == "2":
        return record
    if major != "1":
        raise ValueError(f"unknown step record version {record.get('schema_version')!r}")

    def _up(cites: Any) -> list[dict[str, Any]]:
        return [
            {"ref": c, "locator": None, "rights": None, "hash": None}
            for c in (cites or [])
            if isinstance(c, str) and c
        ]

    out = json.loads(json.dumps(record))
    out["schema_version"] = SCHEMA_VERSION
    for step in out.get("steps", []):
        step["cites"] = _up(step.get("cites"))
    for crit in out.get("criteria", []):
        crit["cites"] = _up(crit.get("cites"))
    return out


def read_record(path: Path) -> dict[str, Any]:
    """Read a step record of version 1 or 2, returned in the version 2 shape."""
    return upgrade_record(json.loads(Path(path).read_text(encoding="utf-8")))
