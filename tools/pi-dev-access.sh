#!/bin/bash
# One-time setup on the Pi, run with:  sudo bash pi-dev-access.sh
# Lets the <your-user> account (and Claude over SSH) do the two things renderer development needs
# without a password, and nothing more:
#   1. stop / start / restart the tube service (it must release the screen for tests)
#   2. copy new builds into /opt/tube (<your-user> joins the tube group; /opt/tube becomes group-writable)
#   3. one sudo password lasts 12 hours across all of <your-user>'s sessions (SSH included)
# Undo:  sudo rm /etc/sudoers.d/tube-dev && sudo gpasswd -d <your-user> tube && sudo chmod -R g-w /opt/tube
set -euo pipefail

cat > /etc/sudoers.d/tube-dev <<'EOF'
# tube renderer development: manage only the tube service without a password.
<your-user> ALL=(root) NOPASSWD: /usr/bin/systemctl stop tube, /usr/bin/systemctl start tube, /usr/bin/systemctl restart tube
# One sudo password lasts 12 hours across all of <your-user>'s sessions (home LAN, development only).
Defaults:<your-user> timestamp_type=global, timestamp_timeout=720
EOF
chmod 440 /etc/sudoers.d/tube-dev
visudo -cf /etc/sudoers.d/tube-dev

usermod -aG tube <your-user>
chmod -R g+w /opt/tube
find /opt/tube -type d -exec chmod g+s {} +

echo "Done: <your-user> can now stop/start/restart tube and write to /opt/tube."
