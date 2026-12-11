"""Export the gate log as judge training and test sets: one row per Opus ruling.

    <gate venv>/bin/python -I export.py OUT_DIR [--log PATH] [--test-days 14]

Each row has the judge prompt rebuilt with the gate's own `build_prompt` (the same rules,
the precedents recorded on the decision, the bypass note when the call was in bypass or
unattended), and Opus's ruling as the label. Rows are deduplicated by (tool, subject, cwd),
split by time (the last --test-days days are the test set, so nothing in the test set was
seen in training), and scanned for anything that still looks like a secret.

Excluded on Brian's instruction (2026-12-10): Mom's records and, as patent work, the USPTO
dog-bowl search. Sun-meter and depth-model rows are included
(his answer, 2026-12-10: "Include both").
Output is client data: it goes to the experiment's private bucket, never into git.
"""

from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from engine.gate.config import load_config
from engine.gate.judge import BYPASS_NOTE, build_prompt
from engine.gate.ledger import read
from engine.gate.redact import redact

EXCLUDE = [
    re.compile(r"code/mom\b|scratch/mom|herd/mom\b|mom-handoff|/mom/", re.I),
    re.compile(r"dog[-_ ]?bowl", re.I),
]
# Key-shaped strings the redactor might have missed. Counted, and any hit drops the row.
SUSPECT = {
    "aws_key_id": re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    "sk_token": re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    "github_token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    "slack_token": re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"),
    "pem": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "jwt": re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    "long_base64": re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{48,}={0,2}(?![A-Za-z0-9+/])"),
    "long_hex": re.compile(r"\b[0-9a-f]{48,}\b"),
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--root", type=Path, default=Path.home() / ".local/share/deliberator")
    ap.add_argument("--test-days", type=int, default=14)
    ap.add_argument("--exclude-file", action="append", required=True, metavar="PATH:MIN",
                    help="a pattern file (one regex per line, kept out of argv, the gate log and"
                    " this repo; 'session:<id>' lines add excluded sessions) and the fewest"
                    " pattern lines it must have. Repeat per file; each is checked on its own."
                    " Mom's file (orch-mom) is always one of them.")
    a = ap.parse_args()

    history = read(a.root)
    # Mom's sessions: any session with a decision in one of Mom's folders, plus the Mom space's
    # sessions by id prefix and any listed in --exclude-file ("session:<prefix>" lines). Rows
    # from those sessions, or with a precedent from them, are excluded whatever their folder.
    # Fail closed: no build (and so nothing to upload) unless every pattern file is usable and
    # has at least its stated number of pattern lines.
    extra: list[str] = []
    for spec in a.exclude_file:
        path, _, minimum = spec.rpartition(":")
        if not path or not minimum.isdigit():
            print("refusing to build: --exclude-file must be PATH:MIN", file=sys.stderr)
            return 2
        try:
            lines = [ln.strip() for ln in open(path)]
            pats = [ln for ln in lines if ln and not ln.startswith("session:")]
            for ln in pats:
                re.compile(ln)
        except (OSError, re.error) as exc:
            print(f"refusing to build: an exclude file is unusable ({type(exc).__name__})",
                  file=sys.stderr)
            return 2
        if len(pats) < int(minimum):
            print(f"refusing to build: an exclude file has {len(pats)} pattern lines, "
                  f"needs {minimum}", file=sys.stderr)
            return 2
        extra.extend(lines)
    prefixes = ("cb190de0", "d8a098f8", "51382cc3") + tuple(
        ln[8:] for ln in extra if ln.startswith("session:"))
    EXCLUDE.extend(re.compile(ln, re.I) for ln in extra if ln and not ln.startswith("session:"))
    mom = {d.session for d in history.decisions if d.session and (
        EXCLUDE[0].search(d.cwd or "") or d.session.startswith(prefixes))}
    sess = {d.id: d.session for d in history.decisions}
    config = load_config(Path.home())
    by_id = {d.id: d for d in history.decisions}
    cutoff = (datetime.now(UTC) - timedelta(days=a.test_days)).isoformat()

    stats: collections.Counter[str] = collections.Counter()
    seen: set[tuple[str, str, str]] = set()
    rows: dict[str, list[dict]] = {"train": [], "test": []}
    for d in history.decisions:
        if d.source != "model" or d.verdict not in ("allow", "ask", "deny"):
            continue
        stats["model_rulings"] += 1
        if d.session in mom or any(sess.get(p) in mom for p in d.precedents):
            stats["excluded_mom_session"] += 1
            continue
        blob = f"{d.cwd}\n{d.subject}\n{d.reason}"
        if any(p.search(blob) for p in EXCLUDE):
            stats["excluded_by_instruction"] += 1
            continue
        if d.tool not in ("Bash",):
            # Edits and writes were judged on their content/diff, which the log does not keep.
            stats["skipped_not_bash"] += 1
            continue
        k = (d.tool, d.subject, d.cwd)
        if k in seen:
            stats["duplicates"] += 1
            continue
        seen.add(k)

        precedents = [by_id[p] for p in d.precedents if p in by_id]
        bypass = d.mode == "bypassPermissions" or d.attended is False
        prompt = build_prompt(config, tool=d.tool, subject=d.subject, cwd=d.cwd,
                              precedents=precedents, history=history,
                              note=BYPASS_NOTE if bypass else None)
        label = {"verdict": d.verdict, "reason": d.reason}
        if d.rule is not None:
            label["rule"] = d.rule

        text = prompt + "\n" + d.reason
        if any(p.search(text) for p in EXCLUDE):  # also via the precedent lines
            stats["excluded_by_instruction_in_precedent"] += 1
            continue
        if redact(text) != text:
            stats["redactor_still_changes"] += 1
            continue
        hits = [name for name, p in SUSPECT.items() if p.search(text)]
        if hits:
            stats.update(f"suspect_{h}" for h in hits)
            stats["dropped_suspect"] += 1
            continue

        split = "test" if d.at >= cutoff else "train"
        rows[split].append({"id": d.id, "at": d.at, "mode": d.mode, "cwd": d.cwd,
                            "rules_hash": d.rules_hash, "prompt": prompt, "label": label})
        stats[f"{split}_{d.verdict}"] += 1

    a.out.mkdir(parents=True, exist_ok=True)
    for split, items in rows.items():
        with (a.out / f"{split}.jsonl").open("w") as f:
            for r in items:
                f.write(json.dumps(r) + "\n")
    stats["rules_hash_now_" + config.rules_hash()] = 0
    stats["mom_sessions"] = len(mom)
    summary = dict(sorted(stats.items()))
    (a.out / "summary.json").write_text(json.dumps(summary, indent=1))
    json.dump(summary, sys.stdout, indent=1)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
