#!/usr/bin/env bash
# Deploy a new version: in your clone run  git pull  then  sudo bash deploy/update.sh
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"

if [ -f /opt/cah/data/cah_bot.db ]; then
  cp /opt/cah/data/cah_bot.db "/opt/cah/data/cah_bot.db.bak-$(date +%Y%m%d-%H%M%S)"
fi

rm -rf /opt/cah/app/cards_against_discord
cp -r "$SRC"/cards_against_discord "$SRC"/requirements.txt /opt/cah/app/
/opt/cah/venv/bin/pip install -q -r /opt/cah/app/requirements.txt

cp "$SRC"/deploy/cah.service /etc/systemd/system/cah.service
chown -R cah:cah /opt/cah
chmod 600 /opt/cah/app/.env

systemctl daemon-reload
systemctl restart cah
systemctl status cah --no-pager -l
echo "Updated and restarted cah."
