# Changelog

All notable changes to this project are documented here. The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/), and this project adheres to [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Renamed
- **MAJOR — Project renamed from `conversus` to `deliberator`** (2026-06-23, pre-first-publish). Targets: PyPI package, CLI entry point, Python foundation package (`conversus/` → `deliberator/`; `engine/` and `linter/` unchanged), GitHub repo (`Build-Fractal/conversus-oss` → `Build-Fractal/deliberator`), MCP tool names (`conversus_*` → `deliberator_*`), slash commands (`/conversus:*` → `/deliberator:*`), config filename (`conversus.yml` → `deliberator.yml`), and user dotfile dir (`~/.conversus/` → `~/.deliberator/`). Pre-rename artifacts in `deliberations/`, `specs/`, and pre-2026-06-23 CHANGELOG / CONSTITUTIONAL_CONVERSATIONS entries are preserved verbatim per audit-trail discipline. Tier 2 governance event logged as a substrate-standup carve-out (precedent: v4.2.0 bootstrap-paradox). Full rationale + scope: [RENAME.md](RENAME.md). Targeted publish version: `v1.0.0` as `deliberator`.

### Changed
- **MAJOR — v3.2.3 → v4.0.0 constitutional tier extraction**. CONSTITUTION.md restructured from a flat 28-slot constitution into a hierarchical three-tier system. 10 principles relocated to Tier 1 (Universal) at `../build-fractal/CONSTITUTION.md`; 10 to Tier 2 (Suite) at `../build-fractal/conversus/CONSTITUTION.md`. 6 retained as component-tier in this repo's `CONSTITUTION.md`. 2 retired markers (VI, X) preserved per Principle II number-stability. All prior Sync Impact Report comment blocks preserved as audit trail. Three-deliberation ratification (originating + self-consistency + blind); 12 fixes applied across spec v1 → v2 → v3. See `specs/v4.0.0-tier-extraction/spec.md`.

### Added
- **Step record**: every run writes `<output>/step-record.json`: each agent (one per seat, with provider and model), each step with a stable id, the steps it responds to, input and output SHA-256, cited sources, and, with `step_record_criteria: true`, the criteria agents raised, backed and disputed, with the status a synthesizer or arbiter stated (the engine never computes one). On by default (`step_record: false` turns it off); default prompts are unchanged. `run_pipeline` and `run_engine` take an optional `run_id` and `subject_ref`. Schema: `engine/schema/step-record/v1.schema.json`; guide: `docs/developer-guide/step-record.md`.
- **Step record version 2: cites are objects.** Each cite, on a step or a criterion, is `{ref, locator, rights, hash}`: the reference as written, where in it (` @ <locator>` after the reference), the rights tier the caller gave that source in the new `step_record_sources` config key (copied, never interpreted), and the SHA-256 of the cited file at run time when it is local. Schema: `engine/schema/step-record/v2.schema.json`; the version 1 schema stays, and `read_record` reads both versions.
- `engine/tests/test_mode_provider_matrix.py`: cross-product meta-test closing the **Component-tier Principle XXVI Provisional gap**. Exercises 8 modes × {`mock`, `demo`} = 16 cells end-to-end via `run_pipeline()`, plus 13 dispatch-only provider-instantiation checks covering every other registered provider (`anthropic`, `openai`, `claude-code`, `claude-desktop`, `aider`, `opencode`, `codex`, `copilot`, `gemini`, `pi`, `ollama`, `llama-cpp`, `vllm`). Source-of-truth assertions pin the parametrize breadth to `conversus.schemas.modes.VALID_MODES` and `engine.execution.providers.PROVIDER_REGISTRY`; adding a new mode or provider without updating the matrix trips the meta-test. CONFORMANCE.md XXVI row flipped Provisional → Satisfied (closed 2026-05-11).
- `linter/tier_coherence.py`: tier-coherence linter satisfying Constitutional Inclusion Criterion 1 for v4.0.0. Checks (a) cross-tier duplication via dual-signal (identity-marker + 5-gram Jaccard >0.85) with escape-hatch exclusion list; (b) post-relocation orphans; (c) cross-reference resolution (filesystem paths AND canonical monorepo GitHub URLs per v4.0.0 erratum C1); (d) version-field consistency. Plus weakening-words flagging per spec §6.10.
- `scripts/v4-tier-extraction.py`: one-shot relocation script that produced the v4.0.0 tier split with byte-equal preservation verification. Reusable for any future tier-restructure amendment that needs byte-equality guarantees.
- `scripts/v4-url-references.py`: idempotent conversion script for the v4.0.0 erratum C1 — converts filesystem-relative cross-tier references to canonical GitHub URLs. Re-runnable when the canonical URL prefix changes (e.g., future build-fractal/ extraction to its own repo).
- `CONFORMANCE.md`: this repo's formal conformance declaration to the build-fractal/conversus suite governance contract. Status: Provisional (5 open remediations: V, XII, XXII, XXIV, XXVI). Inheritance references use canonical GitHub URLs for standalone repo usability.
- Suite admission via Q2 ADMIT-PROVISIONAL of originating deliberation 2026-05-06.

### Fixed
- **v4.0.0 erratum C1 (2026-05-08)**: cross-tier references in `CONSTITUTION.md` and `CONFORMANCE.md` were filesystem-relative paths (`../build-fractal/...`), which broke standalone repo usability — readers cloning conversus-oss alone or viewing it on github.com saw dangling references to nonexistent paths. Erratum converts all such references to canonical GitHub URLs (`https://github.com/Build-Fractal/build-fractal-mono/blob/main/...`). Single-source-of-truth model preserved; repo standalone usability restored. No principle text changed. See `specs/v4.0.0-tier-extraction/spec.md` §13 v4 fixes subsection.

## [0.4.0] - 2026-05-01

The "Principle XXVIII era" — constitutional discipline established and applied across 30+ PRs.

### Added

- **Constitution v2.5.0 — Principle XXVIII (Test-Fix Boundary Preservation)** ratified with override-with-rationale precedent (#46).
- **Operational scaffolding for XXVIII**: `.github/pull_request_template.md` with structured `test-fix-category` marker (#48), `scripts/lint-test-fixes.py` advisory CI lint with skip-discipline + diff-shape consistency checks (#49), spec 067 §4.6 binding the 4-subagent investigation pattern as canonical first response (#47).
- **Spec 047 (Duration Parser) Phases 1-4**: new `conversus/schemas/duration.py` with `Duration`, `TemporalMatch`, 5-tier parser (ISO 8601 / numeric+unit / colloquial / fiscal / category inference) covering 7 temporal categories. Replaces `_CONSTRAINT_PATTERN` regex in `linter/question_classifier.py`. Adds `extract_temporal_constraints()` API (#82).
- **Spec 061 step 7 — deepeval quality layer**: `engine/tests/test_evals.py` with 5 GEval metrics (Review Independence, Cross-Review Adversarial, Revision Responsiveness, Dispute Specificity, Synthesis Grounding) per spec §3.2.1. All `@pytest.mark.eval`, excluded from default CI (#83).
- **Anthropic-backed deepeval judge**: `_build_judge()` factory using `AnthropicModel` instead of OpenAI default (#85).
- **Claude-code-subprocess judge** (`engine.eval_judge.ClaudeCodeJudge`): closes the OAuth-user gap so the deepeval suite runs without `ANTHROPIC_API_KEY` when both `CONVERSUS_EVAL_PROVIDER` and `CONVERSUS_EVAL_JUDGE_PROVIDER` are set to `claude-code` (#89).
- **Spec 057 SC-003 — settings cascade display**: `engine/handlers.py::status_cli` now shows per-key resolution (env / project / global / default) with new `inspect_settings_cascade` API (#71).
- **Spec 057 SC-004 — per-provider credentials**: storage moves from monolithic `~/.conversus/auth.json` to per-provider `~/.conversus/credentials/{provider}.json` with lazy migration, atomic writes (`os.replace` via `.tmp`), 0o700/0o600 permissions, and per-provider file lock with 200ms timeout (#74).
- **Spec 072 — credential source display**: per-provider source attribution in `conversus status` (per-provider-file / legacy-fallback / env-var / none) via `inspect_credential_source` (#76).
- **Spec 006 Phase 2 — inter-round arbitration completion**: 7 FRs across 5 PRs (#65, #66, #67, #69, #70). Strict validation (FR-003), `arbiter/`→`arbitration/` path rename (FR-006), round-loop parity test (FR-P2-3), template variable wiring (FR-P2-5), influence-aware dispute counting (FR-P2-4), cross-round Resolution Attribution (FR-P2-6), SC-002/003/007/008 end-to-end tests (FR-P2-7), `linter/arbitration_parser.py` (issue #68).

### Changed

- **`engine.dispatch._gated_dispatch` documented**: clarifies actual concurrency semantics (asyncio.gather across agents; fail-fast via `return_exceptions=True` + sequential post-processing). Corrects the prior session's deliberation miscall (#80).
- **`conversus init` writes `.conversus/settings.yml`** (was `settings.json`). Legacy `settings.json` files are preserved on disk and content is migrated on first init (#72).
- **`OutputManager.get_arbitration_path` returns `{base}/arbitration/resolution.md`** (was `{base}/arbiter/`). All path-aware tests updated (#65).
- **`decide --model X` flag** added; threads through to `run_engine` (#52). Regression tests in #56.
- **OAuth marker regex**: drops `subscription` token from preflight to eliminate the false-positive surface (#81).

### Fixed

- **Silent-stub deliberation** when claude-code subprocess returned an error string as agent content (Bug 3a). New `FatalProviderResponseError` aborts the pipeline rather than synthesizing the error string as if it were valid output (#52).
- **claude-code provider model leak** (Bug 3b): the legacy `claude-sonnet-4-20250514` literal substituted with the provider's own default to prevent OAuth sessions hitting unreachable models (#52).
- **`find_project_root` import shadowing** in `engine/handlers.py` (PR #42, pre-0.4.0 — referenced for context).
- **Stale `prior_arbitration_path`** after `retroactive_move_to_round_1` — Round 2's context builders received a path that no longer existed. Surfaced by FR-P2-3's parity test (#66).
- **Cross-round Resolution Attribution wiring void** — template had the section + placeholders shipped, but the runtime never populated `arbitration_paths`/`arbitration_rulings`. Surfaced by FR-P2-6 (#69).
- **Test isolation gap in SC-004**: pre-existing tests patched `DEFAULT_AUTH_PATH` only; with per-provider files now active, those tests would have started reading the user's real OAuth tokens. Fixed by pinning `DEFAULT_CREDENTIALS_DIR` everywhere `DEFAULT_AUTH_PATH` was already pinned (#74).
- **Principle XI single-source-of-truth violation in CLI status**: the `status` command duplicated auth logic instead of delegating to `status_cli` handler. Refactored to delegate (#71).

### Deprecated

- **`specs/EXECUTION-ORDER.md`**: deprecated 2026-05-01. Source of truth is now `specs/STATUS.md` + `git log specs/done/` + `CONSTITUTIONAL_CONVERSATIONS.md`. File preserved as historical artifact (#90).

### Specs closed in 0.4.0

`006`, `057`, `064`, `071`, `072`. Plus 4 reopened/promoted specs added to the active list (`047`, `048`, `056`, `059`) and 7 specs still in active development as of release.

### Verification trail

- **2 conversus deliberations** run during the session: session-review meta-review (verdict: ACCEPTED WITH RECOMMENDATIONS); SC-004 strategy review (verdict: SHIP WITH MODIFICATIONS, all applied).
- **6 production bugs caught by Principle XXVIII discipline** across the 30+ PRs: stale path (#66), wiring void (#69), test isolation gap (#74), Principle XI violation (#71), GEval lazy-init (#83), intrinsic keyword detection (#82), regex-greedy-newline edge case (#70).

### Cross-refs

- `CONSTITUTION.md` v2.5.0 (with override-with-rationale paragraph in SIR)
- `CONSTITUTIONAL_CONVERSATIONS.md` 2026-04-29 entry (governance log of the override)
- `deliberations/071-self-consistency-2026-04-28/`, `deliberations/071-blind-2026-04-28/`, `deliberations/071-blind-v2-2026-04-29/` (XXVIII verification trail)
- `deliberations/session-review-2026-04-29/`, `deliberations/057-sc4-migration-strategy-2026-04-30/`, `deliberations/070-spec-review-2026-04-28/` (other deliberations referenced)

## [0.3.0] and earlier

Pre-0.4.0 history is in git log. Notable closures: spec 042 (12 execution providers), spec 052 (open-source extraction), spec 054 (public documentation), spec 055 (capability registry), spec 064 (capability discovery), spec 066 (constitution v2.3.0), spec 069 (mechanical verification gate / Constitutional Inclusion Criteria gate, v2.4.0).
