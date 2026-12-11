# Gate start-up cost

Every PreToolUse ruling starts a fresh `deliberator gate hook` process. Under memory pressure
(swap nearly full) rulings ran past the judge's limit and the hook answered "could not rule
... timed out", which stopped unattended sessions mid-task. This page records where a
ruling's time and memory went, what was cut, and a proposal for a resident gate if that is
not enough.

## Measured (2026-12-11, unloaded machine)

All with made-up tool calls, a made-up config and a throwaway log; never the live gate.
`/usr/bin/time -l` for the Python process; a 50 ms `ps` sampler for the whole process
tree (Python plus any `claude` children).

| Ruling | Before | After |
|---|---|---|
| Static (allow-list match): wall | 1.10–1.33 s | 0.13 s |
| Static: Python peak RSS | 115 MB | 39 MB |
| Static: instructions retired | 8.1 G | 1.07 G |
| Static: `claude` processes started | 1 (`claude --version`) | 0 |
| Judged (claude-code judge, opus, effort low): wall | 2.42–2.76 s | 1.36–1.62 s |
| Judged: peak process-tree RSS | 294–307 MB | 221–236 MB |
| Judged: Python peak RSS | 110 MB | 38 MB |
| Judged: `claude` processes started | 2 | 1 |

The judge's own call is about 1.2–1.4 s of the judged wall time in both cases.

### Where it went

* **`import engine` (about 1.0 s, ~70 MB).** `engine/__init__.py` imported `engine.sdk`,
  which imports `engine.config`, which imports every execution provider, two of which import
  the `anthropic` and `openai` SDKs at module level. `engine.cli` also imported
  `engine.config` at the top. A ruling uses none of it: the claude-code judge runs the
  `claude` CLI.
* **`claude --version` at import (a ~180 MB Node process, up to 5 s).**
  `engine.providers.anthropic` ran it at import to build a user-agent string, so every
  `deliberator` process, every gate ruling included, started an extra Node process. Under
  swap this is the most expensive part after the judge itself.
* **`engine.auth` (about 55 ms; httpx, rich)**, imported by the CLI group's credentials
  sweep, a DEBUG log the gate has no use for.

What remains on a ruling: Python itself, pydantic and yaml (config and log models), the
gate's own modules, and (judged rulings only) one `claude` process of about 185 MB. With
`graph_uri` set, each ruling also imports `neo4j` (roughly 45 MB, 0.1–0.2 s) and writes to
the graph before it answers; that is unchanged.

## What changed

* `engine/__init__.py` loads `Deliberation`, `Result`, `classify` and `validate` on first use
  (PEP 562 `__getattr__`).
* `engine/_lazy.py`: `lazy_module("anthropic")` imports the SDK on first attribute access.
  Used in `engine/providers/{anthropic,openai}.py` and
  `engine/execution/providers/anthropic.py`; `openai_compat.AsyncOpenAI` is resolved the
  same way. `mock.patch` on these names works as before.
* `CLAUDE_CODE_VERSION` is detected on first use (`claude_code_version()`), not at import.
* `engine/cli/__init__.py` imports `engine.config` inside the commands that use it, and the
  credentials sweep is skipped for `deliberator gate ...`.

No rule, timeout, config or verdict changed. `engine/tests/test_gate_startup.py` checks 32
made-up calls (allow-list, edits in and out of the repo, protected paths, mock-judge allow,
ask and deny, hard asks, permission modes, unattended sessions) through `gate hook` against
verdicts recorded on the code before this change, and that a ruling imports no model SDK and
starts no process when loading the judge.

## Proposal, not built: a resident gate

If rulings still time out under memory pressure, the remaining fixed cost is starting
Python (~0.13 s, ~39 MB) and, for judged rulings, a fresh `claude` process. A resident gate
would remove the first and could later keep a judge warm.

**Shape.** `deliberator gate serve` runs as one per-user process (launchd agent), listening
on a Unix socket at `$GATE_HOME/gate.sock` (mode 0600, in a 0700 folder; the server checks
the peer's uid with `getpeereid`). One request per connection: the hook's JSON in, the
decision JSON out, the same bytes `gate hook` prints today. The server runs the same
`decide()` and `hook_output()`; config and rules are re-read when `gate.yml`'s mtime
changes, so a rule edit never needs a restart.

**Hook.** `gate-hook.sh hook` tries the socket first with a short connect timeout (about
0.2 s), using a tiny client (`nc -U` or a few lines of Python that import nothing from
`engine`). If it cannot connect, it runs `deliberator gate hook` exactly as now. So when
the server is down the gate behaves as it does today, and if that also fails, the launcher
prints the same fail-closed "ask" as today. It never falls open: a connection that opens
but returns nothing, garbage or a non-PreToolUse payload is treated as a failure and the
launcher prints the "ask" (it does not retry in-process, so one ruling is never made twice).

**Limits that stay the same.** The judge timeout stays in `decide()`; the server enforces
the hook's own deadline per request and answers "ask" on expiry, as the process does today.
Requests run concurrently (one asyncio task each) so a slow judge cannot block other
sessions; the log append already takes a file lock.

**Risks.** A long-lived process holds memory all day (about 40 MB idle) and must be
restarted after `install-gate.sh` (the installer would `launchctl kickstart` it). A bug in
the server affects every session at once, which is why the hook falls back to the
per-call process rather than to an answer of its own.
