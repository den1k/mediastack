# Watch-Together via Jellyfin SyncPlay — Design

**Date:** 2026-07-28
**Status:** Approved

## Goal

Watch movies remotely with 1–2 friends at a time, with synced playback that any
participant can play/pause/seek.

## Why Jellyfin SyncPlay

- Plex removed its native Watch Together feature in 2023; stock Plex cannot do this.
- Jellyfin SyncPlay is server-coordinated group playback: any group member's
  play/pause/seek syncs all members. This is the core requirement, built in.
- Rejected alternatives:
  - **Discord/FaceTime screen-share** — one person controls, poor quality, no true sync.
  - **Syncplay desktop app** — every viewer needs the file or a stream URL plus a
    configured desktop player; too much friction for casual friends.

## Client support constraint (verified 2026-07-28)

- **Swiftfin (Apple TV) does NOT support SyncPlay.** Feature request
  [Swiftfin #688](https://github.com/jellyfin/Swiftfin/issues/688) is open and
  marked Blocked; [#826](https://github.com/jellyfin/Swiftfin/issues/826) closed
  as not-planned. No Apple TV Jellyfin client supports SyncPlay today.
- SyncPlay works in the web client and clients built on it: official Jellyfin
  iOS/Android apps, Jellyfin Media Player (desktop).
- **Den's TV path:** official Jellyfin iOS app → AirPlay to Apple TV. AirPlay adds
  slight latency on the TV only; friends' sync is unaffected (the server
  coordinates off the phone's playback position).

## Architecture

### 1. Server (docker-compose.yml)

Re-enable the commented-out `jellyfin` service, updated to current stack patterns:

- Image: `jellyfin/jellyfin:latest`, port `8096`.
- `devices: /dev/dri:/dev/dri` — Intel Quick Sync HW transcoding (free in
  Jellyfin, no license needed). Shared with Plex; both may transcode concurrently.
- `mem_limit: 2g` (Plex has 3g; NAS has 10 GB RAM as of 2026-07-08).
- Watchtower scope label `com.centurylinklabs.watchtower.scope=mediastack`.
- Media mounts **read-only** (`:ro`): same `/movies` and `/tv` shares Plex uses.
  Jellyfin is additive and must not modify the library. Plex stays primary.
- No `/downloads` mount — Jellyfin only needs the final library.

### 2. Remote access (Tailscale device sharing)

- Friends install the free Tailscale app; Den shares the NAS device from the
  Tailscale admin console (emailed invite, one-time acceptance).
- Friends reach Jellyfin at `http://100.75.249.0:8096` over direct WireGuard.
  Nothing is exposed to the public internet; no port forwarding.
- Den on LAN uses `http://<NAS LAN IP>:8096` or the tailnet IP.

### 3. Jellyfin configuration

- Per-friend non-admin accounts; no library management or server admin rights.
- Remote bitrate cap ~8 Mbps per stream (1–2 concurrent remote streams stays
  within home upload bandwidth and Quick Sync capacity).
- Enable QSV hardware transcoding in the Jellyfin dashboard. **Risk:** the
  DS220+ runs kernel 4.4; QSV *low-power* encode mode may not work — use
  standard QSV mode. Verify with a forced-transcode stream before inviting
  friends. Disable tone mapping (HDR→SDR) if it fails on this iGPU/kernel.

### 4. Session flow

1. Any member opens Jellyfin (friends: app or browser; Den: iOS app).
2. Create/join a SyncPlay group (group icon in the player/top bar).
3. Start the movie; any member's play/pause/seek syncs everyone.
4. Den AirPlays the iOS app to the Apple TV.

## Deployment

Existing flow: update `docker-compose.yml` and `setup.sh` in the repo, deploy to
`/volume2/docker/mediastack/` on the NAS (Synology path variant), then
`docker compose up -d`.

## Verification plan

1. Jellyfin WebUI reachable and library populated (movies + TV visible).
2. Forced-transcode stream confirms HW transcoding (ffmpeg process using
   `/dev/dri`, low CPU).
3. Stream over Tailscale from an off-LAN device.
4. Two-device SyncPlay group where the **non-starting** device pauses/seeks and
   the other follows.

## Out of scope

- Replacing Plex (Jellyfin is watch-together only).
- Public HTTPS exposure / reverse proxy.
- Apple TV native SyncPlay (blocked upstream in Swiftfin).
