#!/usr/bin/env bash
# Restart the Cards Against Discord systemd service and show status:
#   sudo bash deploy/restart.sh
set -euo pipefail
systemctl restart cah
systemctl status cah --no-pager -l
