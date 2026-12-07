#!/bin/sh
# Mediastack watchdog: idempotent `compose up -d`, run at boot and every
# 5 minutes by mediastack-boot.timer (installed by setup.sh).
#
# Why not just restart policies?
# - After a NAS reboot Docker's restart policy ignores depends_on ordering,
#   so qBittorrent (network_mode: service:gluetun) starts before gluetun and dies.
# - When gluetun is *recreated* (Watchtower image update, compose change),
#   qBittorrent stays pinned to the old gluetun container ID and can never
#   start again ("cannot join network of a non running container", exit 128).
#   Restart policies and autoheal can't fix that; only compose recreating
#   qbittorrent can. This left downloads dead 2026-11-23 → 2026-11-29.
# `compose up -d` is a no-op when everything is already running, so running
# it on a timer self-heals both cases plus any container that exited.
# Note: a container stopped by hand with `docker stop` is restarted within
# 5 min; disable the timer first (systemctl stop mediastack-boot.timer).

STACK_DIR="$(cd "$(dirname "$0")" && pwd)"
LOG=/var/log/mediastack-boot.log

# Synology keeps docker outside the default PATH for non-login shells.
DOCKER=$(command -v docker || echo /usr/local/bin/docker)

# Wait for the Docker daemon AND the compose plugin to be usable (up to ~4 min;
# the next timer tick retries anyway).
# Container Manager recreates /usr/local/bin/docker and
# /usr/local/lib/docker/cli-plugins/docker-compose on package start, so right
# after boot there is a window where `docker info` works but `docker compose`
# is still an unknown subcommand (prints the docker help, exit 125). Running
# `compose up` in that window is what left qbittorrent stopped on 2026-10-26.
i=0
until "$DOCKER" info >/dev/null 2>&1 && "$DOCKER" compose version >/dev/null 2>&1; do
  i=$((i+1))
  if [ $i -ge 48 ]; then
    echo "$(date): docker/compose not ready, will retry next tick" >> "$LOG"
    exit 1
  fi
  sleep 5
done

cd "$STACK_DIR" || { echo "$(date): stack dir missing" >> "$LOG"; exit 1; }
OUT=$("$DOCKER" compose up -d 2>&1)
RC=$?
# Only log when something actually happened. Running/Waiting/Healthy lines
# are printed on every no-op run (Waiting/Healthy from the gluetun
# service_healthy dependency).
NOISE=' (Running|Waiting|Healthy)$'
if [ $RC -ne 0 ] || echo "$OUT" | grep -Ev "$NOISE" | grep -q .; then
  { echo "=== watchdog $(date) exit=$RC ==="; echo "$OUT" | grep -Ev "$NOISE"; } >> "$LOG"
fi
exit $RC
