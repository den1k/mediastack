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

# Wait for the Docker daemon AND the compose plugin to be usable (up to ~10 min).
# Container Manager recreates /usr/local/bin/docker and
# /usr/local/lib/docker/cli-plugins/docker-compose on package start, so right
# after boot there is a window where `docker info` works but `docker compose`
# is still an unknown subcommand (prints the docker help, exit 125). Running
# `compose up` in that window is what left qbittorrent stopped on 2026-10-26.
i=0
until "$DOCKER" info >/dev/null 2>&1 && "$DOCKER" compose version >/dev/null 2>&1; do
  i=$((i+1))
  if [ $i -ge 120 ]; then
    echo "docker/compose not ready after 10 min, giving up at $(date)" >> "$LOG"
    exit 1
  fi
  sleep 5
done

cd "$STACK_DIR" || { echo "stack dir missing" >> "$LOG"; exit 1; }
"$DOCKER" compose up -d >> "$LOG" 2>&1
echo "compose up exit=$? at $(date)" >> "$LOG"
