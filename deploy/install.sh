#!/usr/bin/env bash
# One-time setup on an Ubuntu/Debian Linode. Run as root from your cloned repo:
#   sudo bash deploy/install.sh
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"

apt-get update
apt-get install -y python3 python3-venv

id cah >/dev/null 2>&1 || useradd --system --home /opt/cah --shell /usr/sbin/nologin cah
mkdir -p /opt/cah/app /opt/cah/data
rm -rf /opt/cah/app/cards_against_discord
cp -r "$SRC"/cards_against_discord "$SRC"/requirements.txt /opt/cah/app/
[ -f /opt/cah/app/.env ] || cp "$SRC"/.env.example /opt/cah/app/.env

python3 -m venv /opt/cah/venv
/opt/cah/venv/bin/pip install -q --upgrade pip
/opt/cah/venv/bin/pip install -q -r /opt/cah/app/requirements.txt

chown -R cah:cah /opt/cah
chmod 600 /opt/cah/app/.env

cp "$SRC"/deploy/cah.service /etc/systemd/system/cah.service
systemctl daemon-reload
systemctl enable cah

echo
echo "Installed Cards Against Discord service (cah). Next:"
echo "  1. sudo nano /opt/cah/app/.env    (set DISCORD_TOKEN, optional DEV_GUILD_ID)"
echo "  2. sudo systemctl start cah && sudo journalctl -u cah -f"
