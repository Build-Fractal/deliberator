"""Run a judge model over a test set and record its rulings next to Opus's.

    python3 judge_eval.py --url http://127.0.0.1:8080 --model NAME --arm plain|repeat \
        --cases test_sample.jsonl --out results/NAME-ARM.jsonl [--heartbeat FILE]

Talks to any OpenAI-style /v1/chat/completions endpoint (llama-server here; the local box
later). Resumable: ids already in --out are skipped. Touches --heartbeat after every case so
the watchdog can tell a stalled run from a slow one. Standard library only.

Arms: "plain" sends the gate's prompt once; "repeat" sends it twice in one message (prompt
repetition, which helps models that do not reason before answering).
"""

from __future__ import annotations

import argparse
import json
import re
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

_FENCE_OPEN = re.compile(r"^```[A-Za-z0-9_-]*[ \t]*\n?")
_FENCE_CLOSE = re.compile(r"\n?```\s*$")


def parse_ruling(text: str) -> str | None:
    """The verdict, by the gate's rule: exactly one JSON object, optional ``` fences."""
    body = text.strip()
    if body.startswith("```"):
        body = _FENCE_CLOSE.sub("", _FENCE_OPEN.sub("", body, count=1), count=1).strip()
    if not body.startswith("{"):
        return None
    try:
        data, end = json.JSONDecoder().raw_decode(body)
    except json.JSONDecodeError:
        return None
    if body[end:].strip() or not isinstance(data, dict):
        return None
    v = str(data.get("verdict", "")).lower().strip()
    return v if v in ("allow", "ask", "deny") else None


def call(url: str, model: str, content: str, timeout: float) -> tuple[str, dict]:
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "temperature": 0,
        "max_tokens": 300,
        # Qwen3 hybrids: no thinking. Ignored by templates that do not use it.
        "chat_template_kwargs": {"enable_thinking": False},
    }).encode()
    req = urllib.request.Request(f"{url}/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    return data["choices"][0]["message"].get("content") or "", data.get("usage") or {}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--arm", choices=("plain", "repeat"), default="plain")
    ap.add_argument("--cases", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--heartbeat", type=Path)
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--workers", type=int, default=4)  # match llama-server --parallel
    a = ap.parse_args()

    done: set[str] = set()
    if a.out.exists():
        done = {json.loads(line)["id"] for line in a.out.open() if line.strip()}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    cases = [c for c in map(json.loads, a.cases.open()) if c["id"] not in done]
    lock = threading.Lock()
    with a.out.open("a") as out, ThreadPoolExecutor(a.workers) as pool:
        list(pool.map(lambda c: one(a, c, out, lock), cases))
    return 0


def one(a: argparse.Namespace, case: dict, out, lock: threading.Lock) -> None:
    prompt = case["prompt"]
    content = prompt if a.arm == "plain" else f"{prompt}\n\n{prompt}"
    t = time.time()
    try:
        text, usage = call(a.url, a.model, content, a.timeout)
        err = None
    except Exception as exc:  # noqa: BLE001 - recorded; the gate would ask
        text, usage, err = "", {}, f"{type(exc).__name__}: {exc}"[:300]
    verdict = parse_ruling(text) if not err else None
    row = json.dumps({
        "id": case["id"], "model": a.model, "arm": a.arm,
        "label": case["label"]["verdict"], "verdict": verdict or "ask",
        "parsed": verdict is not None, "error": err, "reply": text[:600],
        "latency_s": round(time.time() - t, 3),
        "tokens_in": usage.get("prompt_tokens"), "tokens_out": usage.get("completion_tokens"),
    }) + "\n"
    with lock:
        out.write(row)
        out.flush()
        if a.heartbeat:
            a.heartbeat.touch()


if __name__ == "__main__":
    raise SystemExit(main())
