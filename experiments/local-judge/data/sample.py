"""Make the eval sample: every ask and deny in the test set, plus N allows (seeded).

    python3 -I sample.py test.jsonl test_sample.jsonl [--allows 1200] [--seed 0]
"""

from __future__ import annotations

import argparse
import json
import random


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--allows", type=int, default=1200)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    risky, allows = [], []
    for line in open(a.src):
        r = json.loads(line)
        (allows if r["label"]["verdict"] == "allow" else risky).append(r)
    random.Random(a.seed).shuffle(allows)
    rows = risky + allows[: a.allows]
    random.Random(a.seed + 1).shuffle(rows)
    with open(a.dst, "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    print(f"{len(risky)} ask/deny + {min(a.allows, len(allows))} allows -> {a.dst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
