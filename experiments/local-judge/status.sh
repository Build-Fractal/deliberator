#!/usr/bin/env bash
# Check in on the local-judge box from a laptop: instance state, the box's own status.json,
# restarts, and spend so far (instance hours x on-demand price; AWS billing lags a day).
#   ./status.sh            status
#   ./status.sh scores     also print scores.txt if the queue has finished
#   ./status.sh restart    restart the job queue on the box (it resumes where it was)
set -euo pipefail
P=(--profile fractal --region us-east-2)
S3=(--endpoint-url https://s3.us-east-2.amazonaws.com)
out() { aws cloudformation describe-stacks "${P[@]}" --stack-name LocalJudge \
  --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text; }
B=$(out BucketName); I=$(out InstanceId)
declare -A PRICE=([g6.xlarge]=0.8048 [g6e.xlarge]=1.861)

read -r state type launched < <(aws ec2 describe-instances "${P[@]}" --instance-ids "$I" \
  --query 'Reservations[0].Instances[0].[State.Name,InstanceType,LaunchTime]' --output text)
echo "instance $I $type $state (launched $launched)"

# Hours billed: every running interval from CloudTrail is overkill; sum StartInstances..now
# roughly as time since the first launch while running, plus the recorded total of past runs.
hours=$(python3 -I -c 'import sys,datetime as d; t=d.datetime.fromisoformat(sys.argv[1].replace("Z","+00:00")); print(round((d.datetime.now(d.timezone.utc)-t).total_seconds()/3600,2))' "$launched")
[[ $state != running ]] && hours=0
prev=$(aws s3 cp "${S3[@]}" "${P[@]}" --quiet "s3://$B/spend-hours.txt" - 2>/dev/null || echo 0)
echo "this run: ${hours} h; earlier runs: ${prev} h; est. compute spend: \$$(python3 -I -c "print(round(($hours+$prev)*${PRICE[$type]},2))")"

aws s3 cp "${S3[@]}" "${P[@]}" --quiet "s3://$B/status.json" - 2>/dev/null || echo '(no status.json yet: the watchdog writes it 5 minutes after boot)'
aws s3 cp "${S3[@]}" "${P[@]}" --quiet "s3://$B/restarts.log" - 2>/dev/null | tail -5 || true

case ${1:-} in
  scores) aws s3 cp "${S3[@]}" "${P[@]}" --quiet "s3://$B/results/scores.txt" - 2>/dev/null \
            || echo '(no scores yet)' ;;
  restart) aws ssm send-command "${P[@]}" --instance-ids "$I" --document-name AWS-RunShellScript \
             --parameters 'commands=["pkill -f llama-server; rm -f /opt/lj/state/serving; systemctl restart lj-queue"]' \
             --query 'Command.CommandId' --output text ;;
esac
