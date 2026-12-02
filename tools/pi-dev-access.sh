#!/bin/bash
# One-time setup on the Pi, run from your own account with:  sudo bash pi-dev-access.sh
# Lets that account (the one that ran sudo, or DEV_USER=name) do the two things renderer development
# needs without a password, and nothing more:
#   1. stop / start / restart the tube service (it must release the screen for tests)
#   2. copy new builds into /opt/tube (the account joins the tube group; /opt/tube becomes group-writable)
#   3. one sudo password lasts 12 hours across all of the account's sessions (SSH included)
# Undo:  sudo rm /etc/sudoers.d/tube-dev && sudo gpasswd -d <account> tube && sudo chmod -R g-w /opt/tube
set -euo pipefail

DEV_USER="${DEV_USER:-${SUDO_USER:-}}"
if [ -z "$DEV_USER" ] || [ "$DEV_USER" = root ] || ! id "$DEV_USER" >/dev/null 2>&1; then
    echo "Run this with sudo from your own account (or set DEV_USER=<account>)."
    exit 1
fi

cat > /etc/sudoers.d/tube-dev <<EOF
# tube renderer development: manage only the tube service without a password.
$DEV_USER ALL=(root) NOPASSWD: /usr/bin/systemctl stop tube, /usr/bin/systemctl start tube, /usr/bin/systemctl restart tube
# One sudo password lasts 12 hours across all of $DEV_USER's sessions (home LAN, development only).
Defaults:$DEV_USER timestamp_type=global, timestamp_timeout=720
EOF
chmod 440 /etc/sudoers.d/tube-dev
visudo -cf /etc/sudoers.d/tube-dev

usermod -aG tube "$DEV_USER"
chmod -R g+w /opt/tube
find /opt/tube -type d -exec chmod g+s {} +

echo "Done: $DEV_USER can now stop/start/restart tube and write to /opt/tube."
