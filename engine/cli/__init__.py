"""Click CLI for the deliberator deliberation engine.

Provides the ``deliberator`` command group with subcommands:
``run``, ``decide``, ``validate``, ``login``, ``logout``.

Entry point wired via ``pyproject.toml`` as::

    [project.scripts]
    deliberator = "engine.cli:cli"

All user-facing errors are caught and printed cleanly — no raw tracebacks.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
from pathlib import Path

import click

# engine.config is imported inside the commands that use it: it loads every config schema
# and execution provider, and `deliberator gate hook` runs once per tool call.
from engine.cost import estimate_cost
from engine.providers import ProviderError


# ---------------------------------------------------------------------------
# Cost estimation (formatting only — formula in engine.cost)
# ---------------------------------------------------------------------------


def _format_cost_estimate(
    agent_count: int,
    iterations: int,
    has_arbiter: bool,
) -> str:
    """Return a human-readable cost estimate string."""
    phases = estimate_cost(agent_count, iterations, has_arbiter)
    total = sum(phases.values())
    lines = [
        f"Cost estimate: {total} total LLM launches",
        f"  Agents: {agent_count}",
        f"  Iterations: {iterations}",
        f"  Arbiter: {'yes' if has_arbiter else 'no'}",
        "",
        "  Per-phase breakdown:",
    ]
    for phase_name, count in phases.items():
        lines.append(f"    {phase_name}: {count}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI group
# ---------------------------------------------------------------------------


@click.group(
    context_settings={"max_content_width": 120},
    epilog="""\b
Examples:
  # Quick ad-hoc deliberation
  deliberator decide "Should we use Postgres or MongoDB?" --provider anthropic

  # Run a full deliberation from a config file
  deliberator run path/to/deliberator.yml --provider anthropic

  # Check provider authentication status
  deliberator status
""",
)
@click.pass_context
def cli(ctx: click.Context) -> None:
    """Deliberator — competitive multi-agent deliberation engine."""
    # Spec 057 SC-004 verdict: emit a DEBUG-level sweep diff of legacy
    # auth.json keys vs. credentials/ files once per invocation. Stateless
    # — no sentinel file, no in-memory dedup. Best-effort, never raises.
    # Not for `gate`: its hooks run once per tool call and use no stored credentials, and
    # engine.auth alone costs about 55 ms to import (httpx, rich).
    if ctx.invoked_subcommand == "gate":
        return
    from engine.auth import log_unmigrated_credentials_sweep

    log_unmigrated_credentials_sweep()


# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------


@cli.command(
    epilog="""\b
Examples:
  # Run with default mock provider
  deliberator run path/to/deliberator.yml

  # Run with Anthropic provider and a specific model
  deliberator run path/to/deliberator.yml --provider anthropic --model claude-sonnet-4-20250514

  # Run with Claude Code as agent runtime
  deliberator run config.yml --provider claude-code

  # Run with local Ollama (free, no API key)
  deliberator run config.yml --provider ollama --model llama3

  # Run only the review phase
  deliberator run config.yml --provider openai --phase review
""",
)
@click.argument("config_path", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--provider",
    default="mock",
    type=click.Choice(
        ["mock", "demo", "anthropic", "openai", "claude-code", "claude-desktop",
         "aider", "opencode", "ollama", "llama-cpp", "vllm", "codex",
         "copilot", "gemini", "pi"],
        case_sensitive=False,
    ),
    help="Execution provider (default: mock).",
)
@click.option("--model", default=None, help="Override the LLM model identifier.")
@click.option("--rounds", default=None, type=int, help="Override deliberation rounds.")
@click.option(
    "--phase",
    default="all",
    type=click.Choice(
        ["all", "review"],
        case_sensitive=False,
    ),
    help="Phase to run (default: all). More phases will be added as execution paths are implemented.",
)
def run(
    config_path: Path,
    provider: str,
    model: str | None,
    rounds: int | None,
    phase: str,
) -> None:
    """Run a deliberation from a deliberator config file."""
    from engine.cli.progress import RichProgressHandler
    from engine.config import ConfigError  # deferred: slow to import
    from engine.events import CallbackEmitter
    from engine.run import run_engine

    progress_handler = RichProgressHandler()
    rich_emitter = CallbackEmitter(progress_handler)

    try:
        written_paths = asyncio.run(
            run_engine(
                config_path=config_path.resolve(),
                phase=phase,
                provider_name=provider,
                model=model,
                rounds=rounds,
                emitter=rich_emitter,
            )
        )
    except (ConfigError, ProviderError) as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)
    except Exception as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)

    for p in written_paths:
        click.echo(str(p))


# ---------------------------------------------------------------------------
# validate
# ---------------------------------------------------------------------------


@cli.command(
    epilog="""\b
Examples:
  # Validate a config file
  deliberator validate path/to/deliberator.yml

  # Validate and classify a question for deliberation sufficiency
  deliberator validate path/to/deliberator.yml --question "Is this clear enough?"
""",
)
@click.argument("config_path", type=click.Path(exists=True, path_type=Path))
@click.option("--question", default=None, help="Classify a question for deliberation sufficiency.")
def validate(config_path: Path, question: str | None) -> None:
    """Validate a deliberator config and print a cost estimate."""
    from engine.config import ConfigError, parse_config  # deferred: slow to import
    try:
        config = parse_config(config_path.resolve())
    except ConfigError as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)

    click.echo(f"Config valid: {config_path}")
    click.echo(f"Mode: {config.mode}")
    click.echo("")
    click.echo(
        _format_cost_estimate(
            agent_count=len(config.agents),
            iterations=config.iterations,
            has_arbiter=config.arbiter is not None,
        )
    )

    if question is not None:
        from linter.question_classifier import classify_question

        result = classify_question(question)
        click.echo("")
        click.echo(f"Question classification: {'sufficient' if result.sufficient else 'insufficient'}")
        if result.reason:
            click.echo(f"  Reason: {result.reason}")


# ---------------------------------------------------------------------------
# decide
# ---------------------------------------------------------------------------


def _find_project_root() -> Path:
    """Locate the deliberator project root (directory containing presets/).

    Delegates to :func:`engine._root.find_project_root`.
    """
    from engine._root import find_project_root
    from engine.config import ConfigError  # deferred: slow to import

    try:
        return find_project_root(marker="presets")
    except FileNotFoundError as exc:
        raise ConfigError(str(exc)) from exc


@cli.command(
    epilog="""\b
Examples:
  # Quick ad-hoc deliberation with Anthropic
  deliberator decide "Should we use Postgres or MongoDB?" --provider anthropic

  # Cooperative deliberation with JSON output
  deliberator decide "Should we use Postgres or MongoDB?" --provider anthropic --mode cooperative --format json

  # Use a different deliberation mode
  deliberator decide "Build vs buy?" --provider openai --mode red-blue
""",
)
@click.argument("question", type=str)
@click.option(
    "--provider",
    default="mock",
    type=click.Choice(
        ["mock", "demo", "anthropic", "openai", "claude-code", "claude-desktop",
         "aider", "opencode", "ollama", "llama-cpp", "vllm", "codex",
         "copilot", "gemini", "pi"],
        case_sensitive=False,
    ),
    help="Execution provider (default: mock).",
)
@click.option(
    "--mode",
    default="cooperative",
    type=click.Choice(
        ["cooperative", "winner-take-all", "prisoners-dilemma", "red-blue"],
        case_sensitive=False,
    ),
    help="Deliberation mode (default: cooperative).",
)
@click.option("--model", default=None, help="Override the LLM model identifier.")
@click.option(
    "--output",
    "output_dir",
    default=None,
    type=click.Path(path_type=Path),
    help="Output directory (default: temp dir, cleaned up after).",
)
@click.option(
    "--format",
    "output_format",
    default="rich",
    type=click.Choice(["rich", "json"], case_sensitive=False),
    help="Output format (default: rich).",
)
def decide(question: str, provider: str, mode: str, model: str | None, output_dir: Path | None, output_format: str) -> None:
    """Run an ad-hoc deliberation on a natural-language question.

    Generates a temporary deliberator config using pragmatist + devils-advocate
    presets, runs the full pipeline, and prints structured results.
    """
    from engine.config import ConfigError  # deferred: slow to import
    # Validate non-empty question
    stripped = question.strip()
    if not stripped:
        click.echo("Error: question must not be empty.", err=True)
        sys.exit(1)

    # Classify question — warn if insufficient but don't block
    from linter.question_classifier import classify_question

    classification = classify_question(stripped, mode="non-interactive")
    if not classification.sufficient:
        click.echo(
            f"Warning: {classification.reason}",
            err=True,
        )

    # Resolve ad-hoc config via shared builder
    try:
        from engine.adhoc import build_adhoc_config

        config_path, question_path, tmp_dir = build_adhoc_config(
            question=stripped,
            mode=mode,
            output_dir=output_dir,
        )
        use_temp_output = output_dir is None
        effective_output = (tmp_dir / "output") if use_temp_output else output_dir.resolve()
    except ConfigError as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)

    try:
        # Run pipeline
        from engine.cli.progress import RichProgressHandler
        from engine.events import CallbackEmitter
        from engine.run import run_engine

        progress_handler = RichProgressHandler()
        rich_emitter = CallbackEmitter(progress_handler)

        try:
            asyncio.run(
                run_engine(
                    config_path=config_path.resolve(),
                    provider_name=provider,
                    model=model,
                    emitter=rich_emitter,
                )
            )
        except (ConfigError, ProviderError) as exc:
            click.echo(f"Error: {exc}", err=True)
            sys.exit(1)
        except Exception as exc:
            click.echo(f"Error: {exc}", err=True)
            sys.exit(1)

        # Parse synthesis output
        synthesis_path = effective_output / "summary" / "final.md"
        if not synthesis_path.exists():
            click.echo(
                "Error: Synthesis output not found — pipeline may have failed.",
                err=True,
            )
            sys.exit(1)

        synthesis_text = synthesis_path.read_text(encoding="utf-8")

        from linter.output_contract import parse_synthesis

        try:
            result = parse_synthesis(synthesis_text, mode=mode)
        except ValueError as exc:
            click.echo(f"Error: Failed to parse synthesis: {exc}", err=True)
            sys.exit(1)

        # Print formatted output based on output format
        if output_format == "json":
            click.echo(result.model_dump_json(indent=2))
        else:
            from engine.cli.render import render_result

            render_result(result)

    finally:
        # Clean up temp dir if we created the output there
        if use_temp_output and tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# review (structured review, spec 074)
# ---------------------------------------------------------------------------


@cli.command(
    epilog="""\b
Examples:
  # Review a plan with three default reviewers (correctness, risk, clarity)
  deliberator review plan.md --provider anthropic

  # Review generated output from stdin, as a CI gate (exit 0 pass, 1 changes, 2 block)
  some-generator | deliberator review - --provider claude-code --gate --format json

  # Choose reviewers and their lenses
  deliberator review spec.md -r "sec:security and abuse" -r "ops:operability" --no-arbiter
""",
)
@click.argument("targets", nargs=-1, required=True)
@click.option(
    "--provider",
    default="mock",
    type=click.Choice(
        ["mock", "anthropic", "openai", "claude-code", "claude-desktop", "aider", "opencode",
         "ollama", "llama-cpp", "vllm", "codex", "copilot", "gemini", "pi"],
        case_sensitive=False,
    ),
    help="Execution provider (default: mock).",
)
@click.option("--model", default=None, help="Model for every reviewer and the arbiter.")
@click.option(
    "--reviewer", "-r", "reviewer_specs", multiple=True,
    help='A reviewer as "name:lens". Repeat for more. Default: correctness, risk, clarity.',
)
@click.option("--no-arbiter", is_flag=True, help="Leave contested findings contested.")
@click.option(
    "--out", "out_dir", default=".deliberator/reviews", type=click.Path(path_type=Path),
    show_default=True, help="Where runs are written (one folder per run).",
)
@click.option(
    "--format", "output_format", default="markdown",
    type=click.Choice(["markdown", "json"], case_sensitive=False),
    help="What to print: the rendered review or review.json.",
)
@click.option("--gate", is_flag=True, help="Exit 0 pass, 1 changes, 2 block.")
@click.option(
    "--repeat", default=1, show_default=True, type=click.IntRange(1, 20),
    help="Run the review this many times (trials), then analyse them with `deliberator trials`.",
)
@click.option(
    "--effort", default="low", show_default=True,
    type=click.Choice(["low", "medium", "high"], case_sensitive=False),
    help="claude-code only: how much the model thinks (thinking is billed as output).",
)
def review(
    targets: tuple[str, ...],
    provider: str,
    model: str | None,
    reviewer_specs: tuple[str, ...],
    no_arbiter: bool,
    out_dir: Path,
    output_format: str,
    gate: bool,
    repeat: int,
    effort: str,
) -> None:
    """Review files (or stdin as "-") with a terse structured deliberation.

    Reviewers find problems, challenge each other's findings, answer objections, and an
    arbiter rules only on what stays contested. Output: review.json, review.md, graph.json
    and the full record under --out. Needs lattice-graph: scripts/lattice-wheel.sh --install.
    """
    from engine.config import ConfigError  # deferred: slow to import
    from engine.review.service import (
        ReviewInputError,
        load_targets,
        parse_reviewers,
        review_targets,
    )

    try:
        loaded = load_targets(targets, stdin=sys.stdin)
        reviewers = parse_reviewers(reviewer_specs)
        for n in range(repeat):
            result = asyncio.run(review_targets(
                loaded, provider=provider, out_dir=out_dir, model=model, reviewers=reviewers,
                arbiter=not no_arbiter, effort=effort,
            ))
            if repeat > 1:
                click.echo(f"trial {n + 1}/{repeat}: {result.verdict} ({result.run_id})", err=True)
    except ImportError as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(3)
    except (ReviewInputError, ConfigError, ProviderError, ValueError) as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(3)

    if output_format == "json":
        click.echo(result.model_dump_json(indent=1))
    else:
        click.echo((Path(result.run_dir) / "review.md").read_text(encoding="utf-8"))
        click.echo(f"Run written to {result.run_dir}", err=True)
    if repeat > 1:
        from engine.review.trials import run_trials

        report = run_trials(out_dir)
        click.echo(f"Trials: {len(report.out_of_bounds)} of {len(report.runs)} runs out of bounds; "
                   f"see {out_dir / 'trials.md'}", err=True)
    if gate:
        sys.exit(result.exit_code)


# ---------------------------------------------------------------------------
# trials
# ---------------------------------------------------------------------------


@cli.command(
    epilog="""\b
Examples:
  # Five trials of one review, then the analysis
  deliberator review install.sh --provider claude-code --model haiku --repeat 5
  deliberator trials

  # Declare that plan-v2's review depends on plan-v1's (run ids or subject hashes)
  deliberator trials --link 20261108T101500-plan-v2-md 20261108T100000-plan-v1-md

  # CI: fail when any run is out of bounds or a dependency rule is broken
  deliberator trials --gate
""",
)
@click.argument(
    "root", required=False, default=".deliberator/reviews",
    type=click.Path(path_type=Path, file_okay=False),
)
@click.option(
    "--link", "links", nargs=2, multiple=True, metavar="FROM TO",
    help="Record that FROM depends on TO (run ids or subject hashes). Repeatable.",
)
@click.option(
    "--tolerance", default=0.75, show_default=True, type=float,
    help="How far (in verdict levels: pass 0, changes 1, block 2) a run may sit from the fit.",
)
@click.option(
    "--format", "output_format", default="markdown",
    type=click.Choice(["markdown", "json"], case_sensitive=False),
)
@click.option("--gate", is_flag=True, help="Exit 1 when any run is out of bounds.")
def trials(
    root: Path, links: tuple[tuple[str, str], ...], tolerance: float, output_format: str,
    gate: bool,
) -> None:
    """Link review runs into trials and flag the ones that are out of bounds.

    Runs of the same input and setup are reruns of one trial. Findings are matched across runs
    into issues with a stand rate. A constrained fit picks one verdict level per input that
    respects declared dependencies; runs far from it, runs that miss issues the others agree
    on, runs that alone raise serious issues, and runs with unusual token use are flagged.
    Writes trials.json, trials.md and trials.graph.json into ROOT.
    """
    try:
        from engine.review.trials import add_link, render_markdown, run_trials

        for source, target in links:
            add_link(root, "depends_on", source, target)
        if not root.is_dir():
            click.echo(f"Error: no reviews at {root}", err=True)
            sys.exit(3)
        report = run_trials(root, tolerance=tolerance)
    except ImportError as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(3)
    if output_format == "json":
        click.echo(report.model_dump_json(indent=1))
    else:
        click.echo(render_markdown(report))
    if gate:
        sys.exit(report.exit_code)


# ---------------------------------------------------------------------------
# login
# ---------------------------------------------------------------------------


@cli.command(
    epilog="""\b
Examples:
  # Log in to Anthropic via OAuth
  deliberator login anthropic

  # Log in to OpenAI
  deliberator login openai
""",
)
@click.argument("provider", type=str)
def login(provider: str) -> None:
    """Log in to a model provider via OAuth."""
    from engine import auth

    try:
        auth.login(provider)
    except ProviderError as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)

    click.echo("Login successful")


# ---------------------------------------------------------------------------
# logout
# ---------------------------------------------------------------------------


@cli.command(
    epilog="""\b
Examples:
  # Log out of Anthropic
  deliberator logout anthropic

  # Log out of OpenAI
  deliberator logout openai
""",
)
@click.argument("provider", type=str)
def logout(provider: str) -> None:
    """Log out of a model provider."""
    from engine import auth

    auth.logout(provider)
    click.echo("Logged out")


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------


@cli.command(
    epilog="""\b
Examples:
  # Check authentication status for all providers
  deliberator status
""",
)
def status() -> None:
    """Show authentication status and the effective settings cascade.

    Delegates to ``engine.handlers.status_cli`` which is the canonical
    surface-aware handler (constitution principle XI — single source
    of truth).  See spec 057 SC-003 for the settings-cascade table.
    """
    from engine.handlers import status_cli

    status_cli()


# ---------------------------------------------------------------------------
# skills + skill — spec 059 Phase 2 CLI skill viewer
# ---------------------------------------------------------------------------


@cli.command(
    epilog="""\b
Examples:
  # List all available skills with summaries
  deliberator skills
""",
)
def skills() -> None:
    """List all available deliberator skills with their summaries.

    Spec 059 Phase 2 — exposes the same guided-workflow content that
    Claude Code users get via ``/deliberator:*`` slash commands, but
    accessible from the terminal. The skill content lives in
    ``claude-code-plugin/skills/<name>/SKILL.md`` (single source of
    truth, principle XI).
    """
    from engine.handlers import skills_cli

    skills_cli()


@cli.command(
    epilog="""\b
Examples:
  # Print the guided workflow for the decide skill
  deliberator skill decide

  # Print the guided workflow for the run skill
  deliberator skill run
""",
)
@click.argument("name", type=str)
def skill(name: str) -> None:
    """Print the SKILL.md guided workflow for a named capability.

    Spec 059 Phase 2 — companion to ``deliberator skills`` (the lister).
    This command prints the full SKILL.md text for one named skill,
    giving CLI users access to the same guided workflow that Claude
    Code users get via the corresponding slash command.
    """
    from engine.handlers import skill_cli

    skill_cli(name)


# ---------------------------------------------------------------------------
# context (debug)
# ---------------------------------------------------------------------------


@cli.command(
    epilog="""\b
Examples:
  # Print the detected invocation context (interactive terminal)
  deliberator context

  # Simulate CI context
  CI=1 deliberator context

  # Simulate Claude Code session context
  CLAUDECODE=1 deliberator context

  # Force JSON output even on a TTY
  deliberator context --json
""",
)
@click.option(
    "--json",
    "as_json",
    is_flag=True,
    default=False,
    help="Output as machine-readable JSON instead of a formatted table.",
)
def context(as_json: bool) -> None:
    """Print the detected invocation context and exit.

    Debug helper for spec 042 Phase 2.0.  Resolves which provider,
    renderer, and exit code scheme would be selected for the current
    shell environment without actually running a deliberation.

    Useful for verifying that context detection works correctly in CI,
    cron, hooks, and Claude Code sessions before committing to a
    specific deliberator.yml configuration.
    """
    from engine.cli.context import detect_context

    ctx = detect_context()

    if as_json:
        import json as _json
        payload = {
            "is_tty": ctx.is_tty,
            "is_ci": ctx.is_ci,
            "is_claude_code_session": ctx.is_claude_code_session,
            "is_background": ctx.is_background,
            "default_provider": ctx.default_provider,
            "renderer": ctx.renderer,
            "exit_code_scheme": ctx.exit_code_scheme,
            "env": ctx.env,
            "argv": list(ctx.argv),
        }
        click.echo(_json.dumps(payload, indent=2))
        return

    # Formatted table output
    from rich.console import Console
    from rich.table import Table

    console = Console()
    table = Table(title="Deliberator Invocation Context", show_header=True)
    table.add_column("Field", style="bold cyan")
    table.add_column("Value", style="white")

    def _bool(v: bool) -> str:
        return "[green]true[/green]" if v else "[dim]false[/dim]"

    table.add_row("is_tty", _bool(ctx.is_tty))
    table.add_row("is_ci", _bool(ctx.is_ci))
    table.add_row("is_claude_code_session", _bool(ctx.is_claude_code_session))
    table.add_row("is_background", _bool(ctx.is_background))
    table.add_row("", "")
    table.add_row("default_provider", f"[bold yellow]{ctx.default_provider}[/bold yellow]")
    table.add_row("renderer", f"[bold yellow]{ctx.renderer}[/bold yellow]")
    table.add_row("exit_code_scheme", f"[bold yellow]{ctx.exit_code_scheme}[/bold yellow]")

    if ctx.env:
        table.add_row("", "")
        table.add_row(
            "env (consulted)",
            "\n".join(f"{k}={v}" for k, v in sorted(ctx.env.items())),
        )

    console.print(table)


# ---------------------------------------------------------------------------
# mcp
# ---------------------------------------------------------------------------


@cli.command(
    epilog="""\b
Examples:
  # Start the MCP server (stdio transport, for use with Claude Code / Cursor)
  deliberator mcp

  # Add to Claude Code via CLI
  claude mcp add deliberator -- deliberator mcp
""",
)
def mcp() -> None:
    """Start the Deliberator MCP server (stdio transport).

    Launches an MCP-compatible server that exposes deliberator deliberation
    tools to editors such as Claude Code, Cursor, and Windsurf.

    Requires the mcp extras: pip install deliberator[mcp]

    Tools exposed:
      deliberator_validate — validate a YAML config and estimate cost
      deliberator_run      — validate config and parse/run a deliberation
      deliberator_decide   — run an ad-hoc deliberation on a question

    Transport: stdio (launched by the editor process, not by the user)
    """
    try:
        from mcp.server.fastmcp import FastMCP  # noqa: F401 — presence check only
    except ImportError:
        click.echo(
            "Error: MCP dependencies are not installed.\n"
            "Install them with: pip install deliberator[mcp]",
            err=True,
        )
        sys.exit(1)

    # Import the pre-built FastMCP instance from mcp_server.py.
    # We resolve the path relative to this file so it works regardless of CWD.
    import importlib.util as _ilu

    _server_path = Path(__file__).parent.parent.parent / "mcp_server.py"
    if not _server_path.exists():
        # Installed package layout: mcp_server.py ships as a top-level module.
        try:
            import mcp_server as _mcp_mod
        except ImportError:
            click.echo(
                "Error: mcp_server.py not found. "
                "Re-install the package or run from the repo root.",
                err=True,
            )
            sys.exit(1)
    else:
        _spec = _ilu.spec_from_file_location("mcp_server", _server_path)
        _mcp_mod = _ilu.module_from_spec(_spec)  # type: ignore[arg-type]
        _spec.loader.exec_module(_mcp_mod)  # type: ignore[union-attr]

    _mcp_mod.mcp.run(transport="stdio")


# ---------------------------------------------------------------------------
# init
# ---------------------------------------------------------------------------


@cli.command(
    epilog="""\b
Examples:
  # Init with Claude Code only (default)
  deliberator init

  # Init with multiple runtimes
  deliberator init --runtime claude-code --runtime opencode --runtime gemini

  # Init with Opus as default model
  deliberator init --model opus

  # Re-init to update settings
  deliberator init --force
""",
)
@click.option(
    "--runtime",
    "runtimes",
    multiple=True,
    default=["claude-code"],
    type=click.Choice(
        ["claude-code", "opencode", "copilot", "gemini", "codex", "aider"],
        case_sensitive=False,
    ),
    help="AI runtimes to configure permissions for (repeatable).",
)
@click.option(
    "--provider",
    "default_provider",
    default="claude-code",
    help="Default execution provider.",
)
@click.option(
    "--model",
    "default_model",
    default="sonnet",
    help="Default model identifier.",
)
@click.option(
    "--force",
    is_flag=True,
    default=False,
    help="Overwrite existing settings files.",
)
def init(
    runtimes: tuple[str, ...],
    default_provider: str,
    default_model: str,
    force: bool,
) -> None:
    """Initialize a .deliberator/ directory with runtime permissions.

    Creates the project-level configuration so deliberator agents can
    run non-interactively without permission prompts.  Each runtime
    gets its own config file:

    \b
      claude-code  → .claude/settings.json (permission grants)
      opencode     → .opencode/config.toml (auto_approve)
      copilot      → .github/copilot-settings.json
      gemini       → .gemini/settings.json
      codex        → .codex/settings.json
      aider        → .aider.conf.yml (yes-always, no-auto-commits)

    Run this once per project, then all `deliberator run --provider <runtime>`
    commands work without interactive permission dialogs.
    """
    from engine.project import init_project

    project_root = Path.cwd()
    runtime_list = list(runtimes)

    try:
        created = init_project(
            project_root,
            runtimes=runtime_list,
            default_provider=default_provider,
            default_model=default_model,
            force=force,
        )
    except Exception as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)

    if not created:
        click.echo("Already initialized (use --force to overwrite).")
        return

    click.echo(f"Initialized .deliberator/ in {project_root}")
    for desc, path in created.items():
        rel = path.relative_to(project_root) if path.is_relative_to(project_root) else path
        click.echo(f"  {desc}: {rel}")

    click.echo("")
    click.echo(f"Runtimes configured: {', '.join(runtime_list)}")
    click.echo(f"Default provider: {default_provider}")
    click.echo(f"Default model: {default_model}")
    click.echo("")
    click.echo("You can now run:")
    click.echo(f"  deliberator run deliberator.yml --provider {default_provider}")


# ---------------------------------------------------------------------------
# Spec 064.1 — runtime registration of entry-point-discovered capabilities
# ---------------------------------------------------------------------------
#
# Capabilities shipped by paid wheels (``deliberator-enhanced`` etc.) advertise
# themselves via setuptools entry points under the four functional groups
# defined in :data:`deliberator.registry.discovery.CAPABILITY_GROUPS`. The
# registration call below walks those discoveries and installs each as a
# subcommand on the ``cli`` group. Hand-coded ``@cli.command()`` decorators
# above are unaffected.
from deliberator.registry.runtime import register_discovered_cli_commands

register_discovered_cli_commands(cli)

# Snap-gate subcommand — prototype for Claude Code PreToolUse hook integration.
# Lives in its own module (engine/cli/snap.py) because it has a distinct
# architectural shape (3 agents, single phase, sub-second wall-clock target).
from engine.cli.snap import snap as _snap_command  # noqa: E402

cli.add_command(_snap_command)

# Gate: graph-backed allow/deny/ask hooks (engine/gate), the successor to snap.
from engine.cli.gate import gate as _gate_command  # noqa: E402

cli.add_command(_gate_command)
