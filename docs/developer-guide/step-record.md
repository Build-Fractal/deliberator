# Step record

Code: `engine/step_record.py`, wired in `engine/phases.py` and `engine/run.py`.
Schema: `engine/schema/step-record/v2.schema.json` (kept out of
`engine/schema/v1/`, which holds the per-output envelopes and has its own
version-bump check). Tests: `engine/tests/test_step_record.py`.

A deliberation leaves a tree of markdown files (`<agent>/review.md`,
`<agent>/cross-reviews/<other>.md`, `<agent>/revision.md`, `<agent>/disputes.md`,
`summary/final.md`, `arbitration/resolution.md`, and per-round folders when
`rounds > 1`). The files say *what* each agent wrote. The step record says
*which step answered which*, *which provider and model wrote it*, *what it was
given*, and, when asked for, *which criteria were raised, backed and disputed*.

The engine writes it from its own run state. Deliberator writes the record and
nothing else: it does not score the debate, it never computes a criterion's
status, and it does not write to any graph. A consumer (for example a graph
projector) reads the file and builds what it needs.

## Where it lives

`<output>/step-record.json`, next to `summary/`. Because
`persist_deliberation` copies the whole output tree, the record also lands in
`.deliberator/deliberations/<timestamp>-<slug>/output/step-record.json`.

One JSON document, written once when the run ends, through a temp file and a
rename so a reader never sees half a file. A run that fails or is cancelled
still writes it, with `outcome.status` `failed` or `cancelled` and the steps
that did happen. `PipelineResult.step_record_path` and `PipelineResult.run_id`
say where it went; the record is deliberately not added to `written_files`.

The single-phase path (`run_phase1`, `phase="review"`) writes a record with
the review steps only.

## Turning it on and off

```yaml
step_record: true            # default: write the record
step_record_criteria: false  # default: do not ask agents for CITES / CRITERIA blocks
step_record_sources:         # optional: sources agents may cite, with a rights tier
  - { ref: notes/standard.md, rights: tier-a }
  - { ref: "https://example.org/standard-123", rights: tier-b }
```

With `step_record_criteria` off (the default), every prompt is byte for byte
what it was before the step record existed; a test holds that. With it on,
the engine appends the same block instructions to every prompt in every mode
(`criteria_instructions` in `engine/step_record.py`), rather than editing each
mode's templates.

Building or writing the record never fails a run (Principle V): errors are
logged, and the run's result is unchanged.

## Caller-supplied identity

```python
await run_pipeline(config, provider, emitter,
                   run_id="dlb-example-001",
                   subject_ref={"namespace": "example", "id": "widget-plan", "version": "3"})
```

`run_engine` and `run_phase1` take the same two arguments.

- `run_id` is minted as `dlb-<UTC timestamp>-<8 hex>` when not given. A given
  one must be non-blank, carry no `/` or `\`, and match
  `^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$`, because it goes into every step id.
  A bad one raises `ValueError` before anything is dispatched.
- `subject_ref` is optional as a whole, and so is each of its fields
  (`namespace`, `id`, `version`). The engine copies them and never reads them.
  **These field names are provisional** until the first consumer confirms
  them; they live in one place (`SubjectRef` in `engine/step_record.py` and
  `subject.ref` in the schema), so renaming is a small change.

## Shape

A made-up example, shortened:

```jsonc
{
  "record_type": "deliberator.step-record",
  "schema_version": "2.0.0",
  "run_id": "dlb-example-001",
  "engine_version": "0.4.0",
  "mode": "red-blue",
  "game_form": "stackelberg",
  "config": { "iterations": 1, "rounds": 1, "stagnation": "ignore",
              "arbiter": { "trigger": "always", "timing": "final", "influence": "binding" } },
  "subject": {
    "ref": { "namespace": "example", "id": "widget-plan", "version": "3" },
    "files": [ { "path": "plan.md", "sha256": "…" } ]
  },
  "agents": [
    { "id": "alice", "kind": "ai", "role": "red",  "provider": "mock", "model": "model-x", "docs": [] },
    { "id": "bob",   "kind": "ai", "role": "blue", "provider": "mock", "model": "model-x", "docs": [] },
    { "id": "synthesizer", "kind": "ai", "role": "synthesizer", "provider": "mock", "model": "model-x", "docs": [] },
    { "id": "judge", "kind": "ai", "role": "arbiter", "provider": "mock", "model": "model-x",
      "docs": [ { "path": "grounding.md", "sha256": "…" } ] }
  ],
  "steps": [
    { "id": "dlb-example-001/r1/review/alice", "round": 1, "phase": "review", "iteration": null,
      "agent": "alice", "target_agent": null, "provider": "mock", "model": "model-x",
      "responds_to": [],
      "inputs": { "files": [ { "path": "plan.md", "sha256": "…" } ], "prompt_sha256": "…" },
      "output": { "path": "alice/review.md", "sha256": "…", "bytes": 412 },
      "status": "ok", "error": null,
      "cites": [ { "ref": "plan.md#launch", "locator": "the second paragraph",
                   "rights": "tier-a", "hash": "…" } ] },
    { "id": "dlb-example-001/r1/cross-review/i1/bob/alice", "phase": "cross-review",
      "agent": "bob", "target_agent": "alice",
      "responds_to": [ "dlb-example-001/r1/review/alice", "dlb-example-001/r1/review/bob" ], "…": "…" }
  ],
  "criteria": [
    { "criterion_id": "alice-K1", "text": "The plan names a launch owner.", "kind": "must",
      "cites": [ { "ref": "plan.md#launch", "locator": "the second paragraph",
                   "rights": "tier-a", "hash": "…" } ], "added_by": "alice",
      "added_in": "dlb-example-001/r1/review/alice", "text_sha256": "…", "supersedes": null,
      "supported_by": [ "dlb-example-001/r1/cross-review/i1/bob/alice" ], "disputed_by": [],
      "status": "required", "status_from": "dlb-example-001/r1/synthesis" }
  ],
  "outcome": { "status": "completed", "termination_reason": null, "rounds_completed": 1,
               "arbitration_ran": true, "final_step": "dlb-example-001/arbitration/final", "error": null },
  "warnings": [],
  "timing": { "started_at": "…", "finished_at": "…",
              "steps": { "dlb-example-001/r1/review/alice": { "duration_ms": 1200 } } }
}
```

### Agents

One agent per seat: two seats on the same model are two agents. Debaters come
first in config order, with their configured `role` (for example `red`/`blue`)
or `null`. The synthesizer, cross-round synthesizer and arbiter are added when
they take a step, with `role` `synthesizer`, `cross-round-synthesizer`,
`arbiter`. `provider` and `model` on an agent are its configuration; `kind` is
always `"ai"` today.

### Steps

One step per dispatch, failed ones included (`status: "failed"`, `error`
set, `output: null`). Phases: `review`, `cross-review`, `revision`,
`disputes`, `synthesis`, `arbitration`, `cross-round-synthesis`.

`provider` and `model` on a step are what that dispatch actually used. A
cross-review runs on the reviewer's provider and model.

`responds_to` lists earlier steps whose output was put in front of the agent:

1. outputs inlined into the prompt (`prior_output_files`);
2. outputs the prompt names by path (templates often point the agent at files
   to read: absolute path, or relative to the config directory);
3. outputs passed as text: a round's synthesis for an arbitration, every
   round's synthesis and inter-round arbitration for the cross-round synthesis.

It records what the pipeline actually did, not what it should have done.
Round 2+ reviews list no prior synthesis because no prompt shows them one
(see "Reading the record" below).

`inputs.files` are the non-step files given or named (target files, agent
docs, the arbiter's docs and grounding), each with its SHA-256.
`inputs.prompt_sha256` is the hash of the exact prompt sent.

`output.path` is relative to the output root; `output.sha256` and `bytes` are
of the file as written (for synthesis, including the engine's metadata block).
When round 2 starts the engine moves round 1's files into `round-1/`; the
recorder follows them, so every `output.path` names where the file is when
the run ends. Input paths are relative to the config directory, or
`<external>/<name>` for a file outside it, so a record never carries an
absolute path or a home directory.

### Stable ids

Every id but the run id is derived from the run id and the step's place:

```
<run_id>/r<round>/review/<agent>
<run_id>/r<round>/cross-review/i<iteration>/<reviewer>/<reviewed>
<run_id>/r<round>/revision/i<iteration>/<agent>
<run_id>/r<round>/disputes/<agent>
<run_id>/r<round>/synthesis
<run_id>/r<round>/arbitration          (timing: inter-round)
<run_id>/cross-round-synthesis
<run_id>/arbitration/final             (timing: final)
```

The same file always yields the same ids, so a projector that MERGEs on them
is idempotent. Steps appear in pipeline order. Two runs with the same run id,
config and mock answers produce records that are equal apart from `timing`
(a test holds that), which is why `timing` is a separate block.

### Cited sources

`cites` on a step comes from an optional block in the agent's output, parsed
with `engine/schema/slot_parser.py`:

```
<<<CITES_BEGIN>>>
- plan.md#launch @ the second paragraph
- https://example.org/standard-123
<<<CITES_END>>>
```

No block, empty list. The files the step was given are in `inputs.files`.

Each cite is an object, the same shape on steps and on criteria:

| Field | What it holds |
|---|---|
| `ref` | The reference exactly as the agent wrote it, `#section` and all. Never parsed or rewritten. |
| `locator` | Where in the source: what follows the first ` @ ` (a section, chunk id, span or short quote). `null` when there is none. |
| `rights` | Copied from the caller's `step_record_sources` entry whose `ref` equals the cite's, or equals it without its `#section`. `null` when the source is not listed or its entry has no rights. The engine never interprets it. |
| `hash` | SHA-256 of the cited file at run time, when `ref` (without `#section`) names a local file: absolute, or relative to the config directory or the output root. `null` for URLs and for files not found. |

A step's cites with the same `ref` and `locator` are kept once. In a
criterion's inline `[cites: …]`, cites are separated by commas, so a locator
there cannot contain a comma or `]`; the CITES block has no such limit.

`hash` and `rights` describe the source when the run happened. A consumer
that keys a criterion by its cites should use `ref` and `locator`.

### Versions

Version 2 changed only `cites`: in version 1 each cite was a plain reference
string. `engine/schema/step-record/v1.schema.json` is kept, and
`read_record(path)` in `engine/step_record.py` reads either version and
returns the version 2 shape (a version 1 cite becomes `{ref}` with the other
fields `null`). No known consumer reads version 1 records yet.

### Criteria

Deliberator has no criteria of its own. When a run is about criteria (what a
good answer must or must not do), turn on `step_record_criteria` and agents
state them in a block, one per line:

```
<<<CRITERIA_BEGIN>>>
- alice-K1 must: The plan names a launch owner. [cites: plan.md#launch @ the second paragraph]
- alice-K2 must_not: The plan depends on one supplier.
- bob-K1 support: clear enough to check
- bob-K3 dispute: not checkable
- alice-K1 status: required
<<<CRITERIA_END>>>
```

- `must` / `must_not` with text proposes a criterion. The instructions ask
  each agent to start new ids with its own name, so independent reviewers do
  not collide. The same id with the same words again counts as support. The
  same id with new words is a new entry with `supersedes` set to the earlier
  wording's `text_sha256`; support and disputes stay with the wording they
  were given to.
- `support` / `dispute` add the step's id to `supported_by` / `disputed_by`
  of the current wording.
- `status:` (`required`, `optional`, `contested`, `dropped`) counts only from
  synthesis, cross-round synthesis and arbitration steps. Arbitration
  outranks synthesis; within a rank the later step wins. `status_from` names
  the step. `null` when no such step stated one.
- Anything unreadable (a line that does not parse, a status from a review, a
  support for an id never proposed) is skipped and noted in `warnings`.

**The engine never computes a status.** It copies what the synthesizer or
arbiter said and which steps backed or disputed each criterion; tallying is
the consumer's job. `criterion_id`, `text`, `kind`, `cites` and `added_by`
are the fields a consumer needs to rebuild a criterion exactly.

## Reading the record: a pipeline behaviour to know

It is pre-existing; the record shows it as it is.

- **Round 2+ reviews are not shown the previous round's synthesis.**
  `build_review_context` sets `PRIOR_ROUND_SECTION=""`
  (in `engine/templates.py`) and no template uses
  `PRIOR_SYNTHESIS_PATH` or `PRIOR_ROUND_DIR`, so a later round starts from
  the target files again; only an inter-round arbitration carries over. An
  empty `responds_to` on a round 2 review is accurate, not a gap in the record.

## Not in scope

Scoring, tallies, votes, graph writes, uploading the record anywhere, and
writing the v4.2.0 JSON envelopes.
