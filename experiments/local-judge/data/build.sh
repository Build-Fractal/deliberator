#!/usr/bin/env bash
# The only way to build the local-judge data set. Brian's scope (2026-12-10): all but Mom and
# patent; sun-meter and depth-model rows included ("Include both").
#   Mom's patterns and sessions: owned by orch-mom, 64 pattern lines.
#   Patent filing (list 1): owned by orch-lakeledger, 65 pattern lines.
#   List 2 (sun meter, depth model) is deliberately NOT passed unless Brian reverses that.
# The pattern files stay in their owners' folders and are read at run time only; the export
# refuses to build (exit 2) if either is missing, unreadable or short.
#   ./build.sh OUT_DIR
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${1:?usage: build.sh OUT_DIR}
MOM=/Users/business-daddy/code/mom/.scratch/51382cc3-scan/names.txt
PATENT=/Users/business-daddy/code/scratch/lakeledger-patent-exclusions/list1-filing.txt
cd ~
~/.local/share/deliberator/venv/bin/python -I "$here/export.py" "$out" \
  --exclude-file "$MOM:64" --exclude-file "$PATENT:65"
python3 -I "$here/sample.py" "$out/test.jsonl" "$out/test_sample.jsonl" --allows 600
