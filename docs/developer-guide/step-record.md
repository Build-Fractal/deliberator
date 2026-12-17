# Step record (proposal)

Status: **design, not implemented.** Schema: `engine/schema/step-record/v1.schema.json` (kept out of `engine/schema/v1/`, which holds the per-output envelopes and has its own version-bump check).

A deliberation today leaves a tree of markdown files (`<agent>/review.md`,
`<agent>/cross-reviews/<other>.md`, `<agent>/revisions/…`, `<agent>/disputes.md`,
`summary/final.md`, `arbitration/resolution.md`, and per-round folders when
`rounds > 1`). The files say *what* each agent wrote; nothing says *which step
answered which*, *which model wrote it*, or *what it was given*. A reader has
to reconstruct that from folder names and the pipeline code.

The step record is one JSON file per run that states it. It is written by the
engine from its own run state, so it never depends on an agent reciting
anything. Deliberator writes the record and nothing else: it does not score
the debate and it does not write to any graph. A consumer (for example a graph
projector) reads the file and builds what it needs.

## Where it lives

`<output>/step-record.json`, next to `summary/`. Because
`persist_deliberation` copies the whole output tree, the record also lands in
`.deliberator/deliberations/<timestamp>-<slug>/output/step-record.json`.

One JSON document, not JSONL: it is written once, when the run ends (finished,
failed or cancelled), with a temp-file-then-rename so a reader never sees half
a file. A run that crashes mid-phase still writes the record from a `finally`,
with `outcome.status: "failed"` and the steps that did happen.

## Shape

```jsonc
{
  "record_type": "deliberator.step-record",
  "schema_version": "1.0.0",
  "run_id": "dlb-20261216T120000Z-3f9a1c2e",
  "engine_version": "4.2.0",
  "mode": "red-blue",
  "game_form": "stackelberg",
  "config": { "iterations": 1, "rounds": 2, "stagnation": "detect",
              "arbiter": { "trigger": "disputes_remain", "timing": "final", "influence": "binding" } },
  "subject": {
    "ref": "example:widget-launch-plan@v3",          // opaque, supplied by the caller; optional
    "files": [ { "path": "plan.md", "sha256": "…" } ] // the target files, relative to the config dir
  },
  "agents": [
    { "id": "attacker", "kind": "ai", "role": "red",  "provider": "mock", "model": "mock-model",
      "docs": [ { "path": "docs/threats.md", "sha256": "…" } ] },
    { "id": "defender", "kind": "ai", "role": "blue", "provider": "mock", "model": "mock-model", "docs": [] },
    { "id": "synthesizer", "kind": "ai", "role": "synthesizer", "provider": "mock", "model": "mock-model", "docs": [] },
    { "id": "judge", "kind": "ai", "role": "arbiter", "provider": "mock", "model": "mock-model",
      "docs": [ { "path": "grounding.md", "sha256": "…" } ] }
  ],
  "steps": [
    {
      "id": "dlb-…/r1/review/attacker",
      "round": 1, "phase": "review", "iteration": null,
      "agent": "attacker", "target_agent": null,
      "responds_to": [],
      "inputs": { "files": [ { "path": "plan.md", "sha256": "…" } ], "prompt_sha256": "…" },
      "output": { "path": "round-1/attacker/review.md", "sha256": "…", "bytes": 2048 },
      "status": "ok", "error": null,
      "cites": [ "plan.md#rollout" ]
    },
    {
      "id": "dlb-…/r1/cross-review/i1/defender/attacker",
      "round": 1, "phase": "cross-review", "iteration": 1,
      "agent": "defender", "target_agent": "attacker",
      "responds_to": [ "dlb-…/r1/review/attacker", "dlb-…/r1/review/defender" ],
      "…": "…"
    }
  ],
  "criteria": [
    {
      "criterion_id": "K1",
      "text": "The rollout names a rollback owner.",
      "kind": "must",
      "cites": [ "plan.md#rollout" ],
      "added_by": "attacker",
      "added_in": "dlb-…/r1/review/attacker",
      "text_sha256": "…",
      "supersedes": null,
      "supported_by": [ "dlb-…/r1/cross-review/i1/defender/attacker" ],
      "disputed_by": [],
      "status": "required",
      "status_from": "dlb-…/r1/synthesis"
    }
  ],
  "outcome": {
    "status": "completed",              // completed | failed | cancelled
    "termination_reason": "converged",  // converged | stagnation | max_rounds | null
    "rounds_completed": 2,
    "arbitration_ran": true,
    "final_step": "dlb-…/arbitration/final"
  },
  "timing": { "started_at": "2026-12-16T12:00:00Z", "finished_at": "2026-12-16T12:04:10Z",
              "steps": { "dlb-…/r1/review/attacker": { "duration_ms": 1200 } } }
}
```

### Agents

Every dispatch target is an agent, including the synthesizer, the
cross-round synthesizer and the arbiter (with `role` set to
`synthesizer`, `cross-round-synthesizer`, `arbiter`). `role` for debaters is
the configured role (for example `red`/`blue` in red-blue mode), else `null`.
`model` is the model the engine dispatched with (the per-agent override, else
the run's model); `null` when the provider picked its own default. `kind` is
always `"ai"` today; the field exists so a person taking a seat later does not
change the shape.

### Steps

One step per dispatch, including failed ones (`status: "failed"`, `error`
set, `output: null`). Phases are the engine's own names: `review`,
`cross-review`, `revision`, `disputes`, `synthesis`, `arbitration`,
`cross-round-synthesis`.

`responds_to` lists the steps whose output was put in front of this agent.
It is taken from what the pipeline actually inlined, not from what the
template says it should have read:

| Step | responds_to |
|---|---|
| review | nothing in round 1; the prior round's synthesis (and inter-round arbitration) in later rounds |
| cross-review A→B, iteration *i* | B's and A's position at *i* (review when *i* = 1, else revision *i*−1) |
| revision A, iteration *i* | A's review, every cross-review of A and every cross-review by A |
| disputes A | every active agent's final revision |
| synthesis | every review, cross-review, final revision and disputes step of the round |
| arbitration | the synthesis (or cross-round synthesis) it rules on |
| cross-round synthesis | each round's synthesis and each inter-round arbitration |

`inputs.files` are the non-step files inlined (target files, agent docs,
arbiter grounding), each with its SHA-256. `inputs.prompt_sha256` is the hash
of the assembled prompt, so two runs given the same prompt can be matched
without storing the prompt.

`output.path` is relative to the output root; `output.sha256` is the hash of
the bytes written (for synthesis, including the engine's metadata block).
When round 2 starts the engine moves round 1's files into `round-1/`; the
recorder rewrites the round-1 paths it already holds, so every `output.path`
names where the file is when the run ends. Paths are always relative (to the output root, or for inputs to the config
directory), so a record never carries a home directory.

### Stable ids

`run_id` is minted once at the start of the run (`dlb-<UTC timestamp>-<8 hex>`)
unless the caller passes one. Every other id is derived from the run id and
the step's position, never from time or randomness:

```
<run_id>/r<round>/<phase>[/i<iteration>]/<agent>[/<target_agent>]
<run_id>/cross-round-synthesis
<run_id>/arbitration/final            (timing: final)
<run_id>/r<round>/arbitration          (timing: inter-round)
```

So the same file always yields the same ids, and a projector that MERGEs on
them is idempotent. Steps appear in pipeline order (round, then phase order,
then iteration, then agent name), so two writes of the same run are
byte-identical apart from `timing`. `timing` is kept separate for that reason.

### Cited sources

`cites` on a step is a list of opaque reference strings. Two sources:

1. Target files and docs the step was given are already in `inputs.files`.
2. References the agent wrote down, from an optional slot block in its output:

   ```
   <<<CITES_BEGIN>>>
   - plan.md#rollout
   - https://example.org/standard-123
   <<<CITES_END>>>
   ```

   parsed with the existing `engine/schema/slot_parser.py`. No slot, empty list.
   Today's templates don't ask for this block; see open question 3.

### Criteria

Deliberator has no criteria of its own. Some deliberations are *about*
criteria (what a good answer must or must not do), and then the record
carries them so a consumer can line them up with its own criterion records.
When no output carries a criteria block, `criteria` is `[]`.

Agents state criteria in an optional slot block, one per line:

```
<<<CRITERIA_BEGIN>>>
- K1 must: The rollout names a rollback owner. [cites: plan.md#rollout]
- K2 must_not: The plan relies on a single region. 
- K1 support
- K3 dispute: too vague to check
- K2 status: contested
<<<CRITERIA_END>>>
```

- A line with `must`/`must_not` and text proposes a criterion (or, with new
  text under an existing id, a reworded one: a new entry with `supersedes`
  pointing at the old one, because a consumer keys criteria by content).
- `support` / `dispute` add the step's id to `supported_by` / `disputed_by`.
- `status:` lines are honoured only from synthesis, cross-round synthesis and
  arbitration steps; the last such step to state a status wins and is named in
  `status_from`. Arbitration outranks synthesis when both state one.

Statuses are `required`, `optional`, `contested`, `dropped`, or `null` when no
synthesizer or arbiter stated one. **The engine never computes a status.** It
records what the synthesizer or arbiter said, and which steps backed or
disputed each criterion; tallying is the consumer's job.

The fields `criterion_id`, `text`, `kind`, `cites` and `added_by` are the ones
a consumer needs to rebuild a criterion exactly (a consumer that keys by a
hash of those fields gets the same key on every re-projection).

## Compatibility

- Nothing existing changes: same markdown files, same paths, same
  `PipelineResult`. The record is one extra file, listed in `written_files`.
- The single-phase path (`phase="review"`) writes a record with review steps only.
- A setting `step_record: false` in `deliberator.yml` turns it off (default on).
- Writing the record never fails a run. An error while building it is logged
  and the run's result is unchanged (Principle V).

## Not in scope

Scoring, tallies, votes, graph writes, uploading the record anywhere, and the
v4.2.0 JSON envelopes (the record points at whatever the step wrote).

## Open questions

1. **Run id:** mint it in the engine, or require/allow the caller to pass one
   (so a consumer can reserve its own id before the run)? Proposal: optional
   `run_id` argument on `run_pipeline`/`run_engine`, minted when absent.
2. **Subject reference:** an opaque `subject.ref` string passed by the
   caller (CLI flag / config key / argument) is the only way a consumer can
   tie a run to its own record of what was deliberated. Acceptable as an
   opaque string, or does the consumer want structure (e.g. `{namespace, id, version}`)?
3. **Templates:** should this change also teach the templates to emit the
   `CITES` and `CRITERIA` blocks (all modes, or only when a config flag asks),
   or ship the parser only and leave template changes to a later change?
   Proposal: parser only now; template changes separately.
4. **Agent identity:** the record uses the agent name as `id`. A consumer
   that wants one identity per model rather than per seat can derive it from
   `model`; is per-seat right?
5. **Pre-existing bug found while reading (not fixed here):** in rounds ≥ 2
   the disputes and synthesis phases collect prior files with
   `get_all_review_paths(…)`, `get_all_cross_review_paths(…)`,
   `get_all_final_revision_paths(…)` and `get_all_disputes_paths(…)` without
   `round_base`. After round 1 is moved, `OutputManager.output_dir` points at
   `round-1/`, so round 2's synthesis is given round 1's files. The record
   will show exactly what was inlined, which makes the bug visible; fixing the
   pipeline is a separate change. Should I file it as an issue?
