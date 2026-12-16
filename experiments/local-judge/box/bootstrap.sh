#!/usr/bin/env bash
# First boot (from the stack's user data): install the queue service and the watchdog timer.
# Later boots need nothing from here: the units are enabled, and lj-queue re-syncs box/ from S3
# before every start, so a `cdk deploy` with a new queue.txt takes effect on the next start.
set -euo pipefail
source /opt/lj/env

cat > /etc/systemd/system/lj-queue.service <<EOF
[Unit]
Description=local-judge job queue
After=network-online.target
Wants=network-online.target
[Service]
Type=simple
Environment=PATH=/usr/local/cuda/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
ExecStartPre=/bin/sh -c 'exec aws s3 sync --quiet --delete s3://$BUCKET/box/ /opt/lj/box/ --region $REGION'
ExecStart=/bin/bash /opt/lj/box/run-queue.sh
Restart=on-failure
RestartSec=60
StandardOutput=append:/opt/lj/results/queue.log
StandardError=append:/opt/lj/results/queue.log
[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/lj-watchdog.service <<EOF
[Unit]
Description=local-judge watchdog
[Service]
Type=oneshot
ExecStart=/bin/bash /opt/lj/box/watchdog.sh
EOF

cat > /etc/systemd/system/lj-watchdog.timer <<EOF
[Unit]
Description=local-judge watchdog every 5 minutes
[Timer]
OnBootSec=5min
OnUnitActiveSec=5min
[Install]
WantedBy=timers.target
EOF

mkdir -p /opt/lj/results /opt/lj/state
systemctl daemon-reload
systemctl enable --now lj-watchdog.timer
systemctl enable --now lj-queue.service
