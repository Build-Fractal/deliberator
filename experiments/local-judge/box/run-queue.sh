#!/usr/bin/env bash
# Runs box/queue.txt top to bottom (systemd: lj-queue.service). Every job is resumable, so the
# watchdog can kill and restart this at any point. Progress goes to $STATE and to S3.
set -euo pipefail
source /opt/lj/env   # BUCKET, REGION
LJ=/opt/lj; BOX=$LJ/box; STATE=$LJ/state; MODELS=$LJ/models; DATA=$LJ/data
LLAMA_TAG=b12655
mkdir -p "$STATE" "$MODELS" "$DATA" "$LJ/results"
touch "$STATE/done"

phase() { echo "$1 $2" > "$STATE/phase"; touch "$STATE/heartbeat"; }   # name, max quiet minutes
push() { aws s3 sync --quiet "$LJ/results" "s3://$BUCKET/results/" --region "$REGION" || true; }

model_field() { awk -F'|' -v n="$1" -v f="$2" '$1 ~ "^"n" *$" {gsub(/^ +| +$/,"",$f); print $f}' "$BOX/models.txt"; }

setup() {
  phase setup 45
  if [[ ! -x $LJ/llama.cpp/build/bin/llama-server ]]; then
    rm -rf "$LJ/llama.cpp"
    git clone --depth 1 --branch "$LLAMA_TAG" https://github.com/ggml-org/llama.cpp "$LJ/llama.cpp"
    touch "$STATE/heartbeat"
    cmake -S "$LJ/llama.cpp" -B "$LJ/llama.cpp/build" -DGGML_CUDA=ON \
      -DCMAKE_CUDA_ARCHITECTURES="89" -DLLAMA_CURL=OFF -DCMAKE_BUILD_TYPE=Release
    cmake --build "$LJ/llama.cpp/build" --target llama-server -j "$(nproc)"
  fi
  touch "$STATE/heartbeat"
  grep -v '^#' "$BOX/models.txt" | while IFS='|' read -r name repo rev file; do
    name=$(echo $name); repo=$(echo $repo); rev=$(echo $rev); file=$(echo $file)
    [[ -s $MODELS/$file ]] && continue
    curl -fL --retry 5 -C - -o "$MODELS/$file.part" "https://huggingface.co/$repo/resolve/$rev/$file"
    mv "$MODELS/$file.part" "$MODELS/$file"; touch "$STATE/heartbeat"
  done
  for _ in $(seq 60); do   # the data is uploaded right after deploy; wait up to 30 minutes
    aws s3 cp --quiet "s3://$BUCKET/data/test_sample.jsonl" "$DATA/" --region "$REGION" && break
    touch "$STATE/heartbeat"; sleep 30
  done
  [[ -s $DATA/test_sample.jsonl ]]
}

serve() {  # start llama-server for a model unless it is already serving it
  local name=$1 file
  [[ -f $STATE/serving && $(cat "$STATE/serving") == "$name" ]] && curl -sf localhost:8080/health >/dev/null && return
  pkill -f llama-server || true; sleep 2
  file=$(model_field "$name" 4)
  # 16k tokens per slot fits the longest prompt repeated; the 30B model gets 2 slots.
  local slots=4; [[ $name == *30b* ]] && slots=2
  nohup "$LJ/llama.cpp/build/bin/llama-server" -m "$MODELS/$file" -ngl 99 \
    -c $((slots * 16384)) --parallel $slots -fa on -ctk q8_0 -ctv q8_0 \
    --host 127.0.0.1 --port 8080 --jinja > "$LJ/results/server-$name.log" 2>&1 &
  echo $slots > "$STATE/slots"
  for _ in $(seq 120); do curl -sf localhost:8080/health >/dev/null && break; sleep 5; done
  curl -sf localhost:8080/health >/dev/null || { echo "server for $name did not come up"; return 1; }
  echo "$name" > "$STATE/serving"
}

run_job() {
  set -- $1
  case $1 in
    setup) setup ;;
    eval)
      phase "eval-$2-$3" 15
      serve "$2"
      python3 "$BOX/judge_eval.py" --url http://127.0.0.1:8080 --model "$2" --arm "$3" \
        --cases "$DATA/test_sample.jsonl" --out "$LJ/results/$2-$3.jsonl" \
        --heartbeat "$STATE/heartbeat" --workers "$(cat "$STATE/slots")"
      push ;;
    *) echo "unknown job: $1" ;;
  esac
}

# A job runs in its own bash process, so `set -e` holds inside it (bash ignores -e in a
# function or subshell whose status is being tested).
if [[ ${1:-} == job ]]; then shift; run_job "$*"; exit 0; fi

while read -r job <&3; do
  grep -qxF "$job" "$STATE/done" && continue
  echo "$job" > "$STATE/current"
  if ! bash "$0" job $job; then
    key=$(echo "$job" | tr ' ' '_'); n=$(( $(cat "$STATE/fails-$key" 2>/dev/null || echo 0) + 1 ))
    echo $n > "$STATE/fails-$key"
    echo "$(date -Is) failed:$job attempt=$n" >> "$STATE/restarts.log"
    if (( n >= 3 )); then echo "$job" >> "$STATE/failed"; echo "$job" >> "$STATE/done"; continue; fi
    exit 1   # systemd restarts the queue after a minute; the job resumes
  fi
  echo "$job" >> "$STATE/done"
done 3< <(grep -v '^#' "$BOX/queue.txt" | sed '/^ *$/d')
pkill -f llama-server || true
push
python3 "$BOX/score.py" "$LJ"/results/*.jsonl > "$LJ/results/scores.txt" || true
push
touch "$STATE/queue-finished"
