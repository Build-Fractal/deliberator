#!/usr/bin/env bash
# Every 5 minutes (lj-watchdog.timer):
#  - a job quiet longer than its phase allows is stalled: restart lj-queue (it resumes).
#    The same job stalling 3 times is marked failed and skipped.
#  - write status.json to S3 so the session on Brian's Mac can check in.
#  - shut the box down when the queue is finished (after 20 idle minutes) or at the hard limit.
set -uo pipefail
source /opt/lj/env   # BUCKET, REGION, HARD_LIMIT_HOURS
STATE=/opt/lj/state; mkdir -p "$STATE"
now=$(date +%s); up=$(cut -d. -f1 /proc/uptime)
read -r phase quiet_max < "$STATE/phase" 2>/dev/null || { phase=starting; quiet_max=45; }
hb=$(stat -c %Y "$STATE/heartbeat" 2>/dev/null || echo "$now")
quiet=$(( (now - hb) / 60 ))
job=$(cat "$STATE/current" 2>/dev/null || echo none)
action=none

if systemctl is-active --quiet lj-queue && (( quiet > quiet_max )); then
  key=$(echo "$job" | tr ' ' '_'); n=$(( $(cat "$STATE/stalls-$key" 2>/dev/null || echo 0) + 1 ))
  echo $n > "$STATE/stalls-$key"
  if (( n >= 3 )); then echo "$job" >> "$STATE/done"; echo "$job" >> "$STATE/failed"; action="gave-up:$job"
  else action="restarted:$job"; fi
  pkill -f llama-server; rm -f "$STATE/serving"
  touch "$STATE/heartbeat"; systemctl restart lj-queue
  echo "$(date -Is) $action quiet=${quiet}m" >> "$STATE/restarts.log"
fi

if [[ -f $STATE/queue-finished ]] && (( (now - $(stat -c %Y "$STATE/queue-finished")) > 1200 )); then
  action="shutdown:finished"
elif (( up > HARD_LIMIT_HOURS * 3600 )); then
  action="shutdown:hard-limit"
fi

done_n=$(grep -c . "$STATE/done" 2>/dev/null || echo 0)
cases=$(cat /opt/lj/results/*.jsonl 2>/dev/null | wc -l)
gpu=$(nvidia-smi --query-gpu=utilization.gpu,memory.used --format=csv,noheader,nounits 2>/dev/null | head -1)
cat > "$STATE/status.json" <<EOF
{"at":"$(date -Is)","uptime_min":$((up/60)),"job":"$job","phase":"$phase","quiet_min":$quiet,
 "jobs_done":$done_n,"result_rows":$cases,"gpu_util_mem":"$gpu","action":"$action",
 "restarts":$(wc -l < "$STATE/restarts.log" 2>/dev/null || echo 0),
 "failed":"$(tr '\n' ';' < "$STATE/failed" 2>/dev/null)"}
EOF
aws s3 cp --quiet "$STATE/status.json" "s3://$BUCKET/status.json" --region "$REGION"
aws s3 cp --quiet "$STATE/restarts.log" "s3://$BUCKET/restarts.log" --region "$REGION" 2>/dev/null
aws s3 sync --quiet /opt/lj/results "s3://$BUCKET/results/" --region "$REGION"

[[ $action == shutdown:* ]] && shutdown -h now
exit 0
