#!/bin/sh
# Boot recovery for the mediastack.
# Fixes the recurring bug where qBittorrent (network_mode: service:gluetun)
# fails to auto-restart after a NAS reboot because Docker's restart policy
# does not honor depends_on ordering. Re-running `compose up -d` brings the
# whole stack up in dependency order (gluetun healthy -> qbittorrent attaches).
# Installed as a systemd oneshot unit by setup.sh (mediastack-boot.service).

STACK_DIR="$(cd "$(dirname "$0")" && pwd)"
LOG=/var/log/mediastack-boot.log
echo "=== boot-recover $(date) ===" >> "$LOG"

# Synology keeps docker outside the default PATH for non-login shells.
DOCKER=$(command -v docker || echo /usr/local/bin/docker)

# Wait for the Docker daemon to be ready (up to ~150s after boot).
i=0
while [ $i -lt 30 ]; do
  if "$DOCKER" info >/dev/null 2>&1; then break; fi
  i=$((i+1)); sleep 5
done

cd "$STACK_DIR" || { echo "stack dir missing" >> "$LOG"; exit 1; }
"$DOCKER" compose up -d >> "$LOG" 2>&1
echo "compose up exit=$? at $(date)" >> "$LOG"
