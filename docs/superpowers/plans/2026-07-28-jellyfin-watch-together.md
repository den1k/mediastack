# Jellyfin SyncPlay Watch-Together Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a Jellyfin server to the mediastack so 1–2 remote friends can watch movies in a SyncPlay group where any member can play/pause/seek.

**Architecture:** Jellyfin runs as an additional container alongside Plex (which stays primary), with read-only mounts of the same media library and shared Intel Quick Sync (`/dev/dri`). Friends reach it over the existing Tailscale tailnet (NAS = `100.75.249.0`); nothing is exposed publicly. Spec: `docs/superpowers/specs/2026-07-28-watch-together-design.md`.

**Tech Stack:** Docker Compose, `lscr.io/linuxserver/jellyfin:latest`, Jellyfin REST API (curl + jq), Synology DSM (SSH as root), Tailscale.

## Global Constraints

- Image: `lscr.io/linuxserver/jellyfin:latest` (linuxserver, matches stack convention: PUID/PGID env).
- Port: `8096`. Memory cap: `mem_limit: 2g`. Watchtower label: `com.centurylinklabs.watchtower.scope=mediastack`.
- Media mounts are **read-only** (`:ro`): `/media/movies`, `/media/tv`. **No** `/downloads` mount.
- NAS: `ssh root@synas.local`, compose dir `/volume2/docker/mediastack/`, media on `/volume2/moviesSSD` and `/volume2/tvSSD` (verified 2026-07-28 — the repo's `/volume1/media/*` Synology comments are stale). If `docker` is not in PATH over SSH, use `/usr/local/bin/docker`.
- HW transcoding: Intel QSV **standard mode** (kernel 4.4 — low-power mode may fail); tone mapping OFF.
- Remote streaming bitrate cap: 8 Mbps (`RemoteClientBitrateLimit: 8000000`).
- Plex is untouched. Jellyfin is additive only.
- Jellyfin API auth header for anonymous/startup calls: `X-Emby-Authorization: MediaBrowser Client="setup", Device="cli", DeviceId="setup", Version="1.0"`. Authenticated calls add `, Token="<ACCESS_TOKEN>"` to the same header.
- Admin credentials: reuse `$MEDIA_USER` / `$MEDIA_PASS` from the NAS `.env` (`/volume2/docker/mediastack/.env`), consistent with the rest of the stack.

---

### Task 1: Add Jellyfin service to repo (docker-compose.yml + setup.sh)

**Files:**
- Modify: `docker-compose.yml` (replace the `── DISABLED ──` jellyfin block, lines ~266–304)
- Modify: `setup.sh` (services summary, after the Plex line ~1017)

**Interfaces:**
- Produces: a `jellyfin` compose service later tasks deploy; container name `jellyfin`, port `8096`, config volume `./config/jellyfin` (local) / `/volume2/docker/mediastack/config/jellyfin` (NAS).

- [ ] **Step 1: Replace the disabled Jellyfin block in `docker-compose.yml`**

Delete the entire commented block from `# ── DISABLED: replaced by Plex (uncomment to revert) ──` through `# ── /DISABLED ──` and put in its place:

```yaml
  # ===========================================================================
  # JELLYFIN — Watch-together (SyncPlay) server
  # WebUI: http://<host>:8096
  # Additive alongside Plex (Plex stays primary): read-only library mounts,
  # no /downloads. Friends connect over Tailscale (no public exposure).
  # Any SyncPlay group member can play/pause/seek for the whole group.
  # ===========================================================================
  jellyfin:
    image: lscr.io/linuxserver/jellyfin:latest
    container_name: jellyfin
    # 2g cap: comfortable for QSV HW transcode sessions, bounded so Plex (3g)
    # and the arr stack still fit in the NAS's 10 GB RAM.
    mem_limit: 2g
    environment:
      - PUID=${PUID}
      - PGID=${PGID}
      - TZ=${TZ}
    ports:
      - "8096:8096"
    volumes:
      # ── LOCAL TESTING ──
      - ./config/jellyfin:/config
      - ./media/movies:/media/movies:ro
      - ./media/tv:/media/tv:ro
      # ── SYNOLOGY: uncomment below, comment above ──
      # - /volume2/docker/mediastack/config/jellyfin:/config
      # - /volume1/media/movies:/media/movies:ro
      # - /volume1/media/tv:/media/tv:ro
    # Intel Quick Sync HW transcoding (free in Jellyfin, no Plex-Pass analog).
    # Shared with Plex; both can transcode concurrently.
    devices:
      - /dev/dri:/dev/dri
    networks:
      - mediastack
    labels:
      - "com.centurylinklabs.watchtower.scope=mediastack"
    restart: unless-stopped
```

- [ ] **Step 2: Update the header comment of `docker-compose.yml`**

Line 3 currently reads:

```
# Radarr + Sonarr + qBittorrent (VPN) + Prowlarr + Plex + Monitor (Telegram bot)
```

Change to:

```
# Radarr + Sonarr + qBittorrent (VPN) + Prowlarr + Plex + Jellyfin (SyncPlay) + Monitor (Telegram bot)
```

- [ ] **Step 3: Add Jellyfin to the setup.sh services summary**

In `setup.sh`, after the line `echo "    Plex:         http://localhost:32400/web"` add:

```bash
echo "    Jellyfin:     http://localhost:8096 (watch-together / SyncPlay)"
```

- [ ] **Step 4: Validate compose syntax**

Run: `docker compose config -q` (in the repo root; requires a populated `.env` — if env vars are missing locally, run `docker compose config -q 2>&1 | grep -v 'variable is not set'` and confirm no YAML errors are reported)
Expected: exit 0 / no YAML parse errors

- [ ] **Step 5: Commit**

```bash
git add docker-compose.yml setup.sh
git commit -m "Add Jellyfin service for SyncPlay watch-together"
```

---

### Task 2: Deploy Jellyfin container to the NAS

**Files:**
- Modify (on NAS, not in repo): `/volume2/docker/mediastack/docker-compose.yml`

**Interfaces:**
- Consumes: the `jellyfin` service block from Task 1.
- Produces: running `jellyfin` container on the NAS, WebUI at `http://synas.local:8096` (LAN) / `http://100.75.249.0:8096` (tailnet).

- [ ] **Step 1: Verify NAS paths and back up the deployed compose file**

```bash
ssh root@synas.local 'ls -d /volume2/moviesSSD /volume2/tvSSD /volume2/docker/mediastack && cp /volume2/docker/mediastack/docker-compose.yml /volume2/docker/mediastack/docker-compose.yml.bak-$(date +%Y%m%d)'
```

Expected: all three paths exist; backup created. If media paths differ, STOP and adjust the volume lines in the next step to the real paths.

- [ ] **Step 2: Add the Jellyfin block to the NAS compose file**

Fetch, edit, push back (do not regenerate the whole file — the NAS copy is the Synology-path variant of the repo file):

```bash
scp root@synas.local:/volume2/docker/mediastack/docker-compose.yml "$SCRATCHPAD/nas-docker-compose.yml"
```

The NAS compose contains a stale, fully-commented legacy `jellyfin:` block ("replaced by Plex", image `jellyfin/jellyfin:latest`, no mem_limit, no `/dev/dri`) — delete it, then insert the Task 1 `jellyfin:` service block (same position: after the `plex:` service), with the **Synology volume lines active** and the local-testing lines removed:

```yaml
    volumes:
      - /volume2/docker/mediastack/config/jellyfin:/config
      - /volume2/moviesSSD:/media/movies:ro
      - /volume2/tvSSD:/media/tv:ro
```

Everything else in the block is identical to Task 1. Then:

```bash
scp "$SCRATCHPAD/nas-docker-compose.yml" root@synas.local:/volume2/docker/mediastack/docker-compose.yml
```

- [ ] **Step 3: Create the config dir and start the container**

```bash
ssh root@synas.local 'mkdir -p /volume2/docker/mediastack/config/jellyfin && cd /volume2/docker/mediastack && docker compose up -d jellyfin'
```

Expected: image pulls, container `jellyfin` starts. (`/usr/local/bin/docker` if `docker` is not found.)

- [ ] **Step 4: Verify the container is up and serving**

```bash
ssh root@synas.local 'docker ps --filter name=jellyfin --format "{{.Status}}" && docker exec jellyfin ls /dev/dri && docker exec jellyfin ls /media/movies | head -3'
curl -s -o /dev/null -w '%{http_code}\n' http://synas.local:8096/web/
```

Expected: status `Up`, `/dev/dri` shows `renderD128`, movie folders listed, HTTP `200` (or `302`).

- [ ] **Step 5: Confirm Plex unaffected**

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://synas.local:32400/identity
```

Expected: `200`.

---

### Task 3: Jellyfin first-run setup + libraries (via API)

**Files:** none (server-side state on the NAS). Run all curl from the workstation against `http://synas.local:8096`.

**Interfaces:**
- Consumes: running container from Task 2; `$MEDIA_USER`/`$MEDIA_PASS` read from NAS `.env`.
- Produces: admin account `$MEDIA_USER`; libraries `Movies` (`/media/movies`) and `TV` (`/media/tv`); `$TOKEN` acquisition recipe used by Tasks 4–5.

- [ ] **Step 1: Read credentials from the NAS .env**

```bash
MEDIA_USER=$(ssh root@synas.local "grep '^MEDIA_USER=' /volume2/docker/mediastack/.env | cut -d= -f2")
MEDIA_PASS=$(ssh root@synas.local "grep '^MEDIA_PASS=' /volume2/docker/mediastack/.env | cut -d= -f2")
```

- [ ] **Step 2: Complete the startup wizard**

```bash
JF=http://synas.local:8096
AUTH='X-Emby-Authorization: MediaBrowser Client="setup", Device="cli", DeviceId="setup", Version="1.0"'
curl -sf -H "$AUTH" "$JF/Startup/Configuration" -X POST -H 'Content-Type: application/json' \
  -d '{"UICulture":"en-US","MetadataCountryCode":"US","PreferredMetadataLanguage":"en"}'
curl -sf -H "$AUTH" "$JF/Startup/User"   # must GET before POST (initializes wizard user)
curl -sf -H "$AUTH" "$JF/Startup/User" -X POST -H 'Content-Type: application/json' \
  -d "{\"Name\":\"$MEDIA_USER\",\"Password\":\"$MEDIA_PASS\"}"
curl -sf -H "$AUTH" "$JF/Startup/RemoteAccess" -X POST -H 'Content-Type: application/json' \
  -d '{"EnableRemoteAccess":true,"EnableAutomaticPortMapping":false}'
curl -sf -H "$AUTH" "$JF/Startup/Complete" -X POST
```

Expected: all return 2xx. If the wizard was already completed (`/Startup/*` returns 404), skip to Step 3.

- [ ] **Step 3: Authenticate and capture the admin token**

```bash
TOKEN=$(curl -sf -H "$AUTH" -H 'Content-Type: application/json' \
  -X POST "$JF/Users/AuthenticateByName" \
  -d "{\"Username\":\"$MEDIA_USER\",\"Pw\":\"$MEDIA_PASS\"}" | jq -r .AccessToken)
ADMIN_AUTH="X-Emby-Authorization: MediaBrowser Client=\"setup\", Device=\"cli\", DeviceId=\"setup\", Version=\"1.0\", Token=\"$TOKEN\""
```

Expected: `$TOKEN` is a non-empty hex string.

- [ ] **Step 4: Create Movies and TV libraries**

```bash
curl -sf -H "$ADMIN_AUTH" -X POST -H 'Content-Type: application/json' \
  "$JF/Library/VirtualFolders?name=Movies&collectionType=movies&refreshLibrary=true&paths=/media/movies" \
  -d '{"LibraryOptions":{"EnableRealtimeMonitor":false}}'
curl -sf -H "$ADMIN_AUTH" -X POST -H 'Content-Type: application/json' \
  "$JF/Library/VirtualFolders?name=TV&collectionType=tvshows&refreshLibrary=true&paths=/media/tv" \
  -d '{"LibraryOptions":{"EnableRealtimeMonitor":false}}'
```

(`EnableRealtimeMonitor:false` — inotify on btrfs-over-old-kernel is unreliable; the periodic scan covers it.)

- [ ] **Step 5: Verify libraries populate**

```bash
curl -sf -H "$ADMIN_AUTH" "$JF/Library/VirtualFolders" | jq -r '.[].Name'
sleep 60
curl -sf -H "$ADMIN_AUTH" "$JF/Items/Counts" | jq '{MovieCount, SeriesCount}'
```

Expected: `Movies` and `TV` listed; after the scan, `MovieCount > 0`.

---

### Task 4: Enable QSV hardware transcoding + remote bitrate cap

**Files:** none (server config via API).

**Interfaces:**
- Consumes: admin account from Task 3, a `MovieCount > 0` library.
- Produces: QSV transcoding + 8 Mbps remote cap, verified working.

- [ ] **Step 0: Acquire the admin token**

```bash
JF=http://synas.local:8096
AUTH='X-Emby-Authorization: MediaBrowser Client="setup", Device="cli", DeviceId="setup", Version="1.0"'
MEDIA_USER=$(ssh root@synas.local "grep '^MEDIA_USER=' /volume2/docker/mediastack/.env | cut -d= -f2")
MEDIA_PASS=$(ssh root@synas.local "grep '^MEDIA_PASS=' /volume2/docker/mediastack/.env | cut -d= -f2")
TOKEN=$(curl -sf -H "$AUTH" -H 'Content-Type: application/json' \
  -X POST "$JF/Users/AuthenticateByName" \
  -d "{\"Username\":\"$MEDIA_USER\",\"Pw\":\"$MEDIA_PASS\"}" | jq -r .AccessToken)
ADMIN_AUTH="X-Emby-Authorization: MediaBrowser Client=\"setup\", Device=\"cli\", DeviceId=\"cli\", Version=\"1.0\", Token=\"$TOKEN\""
```

Expected: `$TOKEN` non-empty.

- [ ] **Step 1: Patch the encoding configuration**

```bash
curl -sf -H "$ADMIN_AUTH" "$JF/System/Configuration/encoding" | jq \
  '.HardwareAccelerationType="qsv"
   | .EnableHardwareEncoding=true
   | .QsvDevice="/dev/dri/renderD128"
   | .VaapiDevice="/dev/dri/renderD128"
   | .EnableIntelLowPowerH264HwEncoder=false
   | .EnableIntelLowPowerHevcHwEncoder=false
   | .EnableTonemapping=false
   | .HardwareDecodingCodecs=["h264","hevc","mpeg2video","vc1"]' \
  > /tmp/encoding.json
curl -sf -H "$ADMIN_AUTH" -X POST -H 'Content-Type: application/json' \
  "$JF/System/Configuration/encoding" -d @/tmp/encoding.json
```

Expected: 2xx. (Low-power encoders explicitly OFF — kernel 4.4 constraint.)

- [ ] **Step 2: Set the 8 Mbps remote bitrate cap**

```bash
curl -sf -H "$ADMIN_AUTH" "$JF/System/Configuration" | jq \
  '.RemoteClientBitrateLimit=8000000' > /tmp/sysconfig.json
curl -sf -H "$ADMIN_AUTH" -X POST -H 'Content-Type: application/json' \
  "$JF/System/Configuration" -d @/tmp/sysconfig.json
```

- [ ] **Step 3: Force a transcode and verify it's hardware-accelerated**

```bash
ITEM=$(curl -sf -H "$ADMIN_AUTH" "$JF/Items?IncludeItemTypes=Movie&Recursive=true&Limit=1" | jq -r '.Items[0].Id')
curl -sf -H "$ADMIN_AUTH" \
  "$JF/Videos/$ITEM/master.m3u8?VideoCodec=h264&AudioCodec=aac&VideoBitrate=2000000&AudioBitrate=128000&api_key=$TOKEN" \
  -o /tmp/master.m3u8 && head -5 /tmp/master.m3u8
sleep 5
ssh root@synas.local 'docker exec jellyfin sh -c "ps aux | grep -o \"[f]fmpeg.*\" | tr \" \" \"\n\" | grep -E \"qsv|vaapi\" | sort -u"'
```

Expected: the m3u8 downloads, and the ffmpeg command line contains `qsv` arguments (e.g. `h264_qsv`). If ffmpeg has already exited, check the newest log instead: `docker exec jellyfin sh -c 'grep -l qsv /config/log/FFmpeg.Transcode-*.log | tail -1'`.
If QSV fails (ffmpeg exits non-zero): retry with `.HardwareAccelerationType="vaapi"` in Step 1 (same iGPU via the VAAPI path); if that also fails, set `"none"` and note that transcodes are software (acceptable for 1–2 streams of 1080p → 8 Mbps on the J4025, but flag it in the final report).

- [ ] **Step 4: Verify no OOM/memory pressure during transcode**

```bash
ssh root@synas.local 'docker stats --no-stream jellyfin plex'
```

Expected: jellyfin well under its 2 GiB limit.

---

### Task 5: Friend accounts with SyncPlay permissions

**Files:** none (server config via API).

**Interfaces:**
- Consumes: admin account from Task 3.
- Produces: users `friend1`, `friend2` (password `watchparty-<name>-2026`, to be changed by friends on first login), non-admin, SyncPlay-enabled; SyncPlay verified server-side.

- [ ] **Step 0: Acquire the admin token**

```bash
JF=http://synas.local:8096
AUTH='X-Emby-Authorization: MediaBrowser Client="setup", Device="cli", DeviceId="setup", Version="1.0"'
MEDIA_USER=$(ssh root@synas.local "grep '^MEDIA_USER=' /volume2/docker/mediastack/.env | cut -d= -f2")
MEDIA_PASS=$(ssh root@synas.local "grep '^MEDIA_PASS=' /volume2/docker/mediastack/.env | cut -d= -f2")
TOKEN=$(curl -sf -H "$AUTH" -H 'Content-Type: application/json' \
  -X POST "$JF/Users/AuthenticateByName" \
  -d "{\"Username\":\"$MEDIA_USER\",\"Pw\":\"$MEDIA_PASS\"}" | jq -r .AccessToken)
ADMIN_AUTH="X-Emby-Authorization: MediaBrowser Client=\"setup\", Device=\"cli\", DeviceId=\"cli\", Version=\"1.0\", Token=\"$TOKEN\""
```

Expected: `$TOKEN` non-empty.

- [ ] **Step 1: Create two friend accounts**

```bash
for NAME in friend1 friend2; do
  curl -sf -H "$ADMIN_AUTH" -X POST -H 'Content-Type: application/json' \
    "$JF/Users/New" -d "{\"Name\":\"$NAME\",\"Password\":\"watchparty-$NAME-2026\"}"
done
```

- [ ] **Step 2: Set each friend's policy (non-admin, SyncPlay allowed, no downloads, no deletes)**

```bash
for NAME in friend1 friend2; do
  ID=$(curl -sf -H "$ADMIN_AUTH" "$JF/Users" | jq -r ".[] | select(.Name==\"$NAME\") | .Id")
  curl -sf -H "$ADMIN_AUTH" "$JF/Users/$ID" | jq \
    '.Policy.IsAdministrator=false
     | .Policy.SyncPlayAccess="CreateAndJoinGroups"
     | .Policy.EnableContentDownloading=false
     | .Policy.EnableContentDeletion=false
     | .Policy.EnableRemoteAccess=true' | jq .Policy > /tmp/policy-$NAME.json
  curl -sf -H "$ADMIN_AUTH" -X POST -H 'Content-Type: application/json' \
    "$JF/Users/$ID/Policy" -d @/tmp/policy-$NAME.json
done
```

Expected: 2xx for each. (Admin account keeps default `CreateAndJoinGroups` access — anyone in the group, host or friend, can play/pause/seek. That is the core requirement.)

- [ ] **Step 3: Verify friend login + server-side SyncPlay group lifecycle**

```bash
FTOKEN=$(curl -sf -H "$AUTH" -H 'Content-Type: application/json' \
  -X POST "$JF/Users/AuthenticateByName" \
  -d '{"Username":"friend1","Pw":"watchparty-friend1-2026"}' | jq -r .AccessToken)
FAUTH="X-Emby-Authorization: MediaBrowser Client=\"setup\", Device=\"cli2\", DeviceId=\"cli2\", Version=\"1.0\", Token=\"$FTOKEN\""
curl -sf -H "$FAUTH" -X POST -H 'Content-Type: application/json' "$JF/SyncPlay/New" -d '{"GroupName":"smoke-test"}'
curl -sf -H "$FAUTH" "$JF/SyncPlay/List" | jq .
curl -sf -H "$FAUTH" -X POST "$JF/SyncPlay/Leave"
```

Expected: friend1 authenticates, can create a SyncPlay group, group appears in `List`, then leaves (group auto-dissolves when empty). Full playback sync is verified on real devices in Task 6. If `SyncPlay/New` 400s because the CLI session has no playback capabilities, that's a non-failure — note it and rely on the Task 6 device test.

---

### Task 6: Ship it — commit/push, memory, and the human checklist

**Files:**
- Create: `/Users/den/.claude/projects/-Users-den-dev-code-mediastack/memory/jellyfin-watch-together.md`
- Modify: `/Users/den/.claude/projects/-Users-den-dev-code-mediastack/memory/MEMORY.md`

**Interfaces:**
- Consumes: everything deployed and verified in Tasks 1–5.

- [ ] **Step 1: Push the repo changes**

```bash
git push origin master
```

- [ ] **Step 2: Write the memory file**

`jellyfin-watch-together.md`:

```markdown
---
name: jellyfin-watch-together
description: Jellyfin (port 8096) runs alongside Plex for SyncPlay watch-together; friends connect via Tailscale device sharing
metadata:
  type: project
---

Jellyfin added 2026-07-28 for remote watch-together (Plex has no Watch Together
since 2023; Swiftfin has no SyncPlay — see Swiftfin issue #688). Runs alongside
Plex ([[plex-hw-transcoding]]), read-only mounts of /volume2/moviesSSD and
/volume2/tvSSD, QSV transcoding, 2g mem cap, remote bitrate capped at 8 Mbps.

Friends: Tailscale device-share of the NAS ([[plex-tailscale-remote]],
NAS = 100.75.249.0), Jellyfin accounts friend1/friend2, SyncPlay
"CreateAndJoinGroups". Den watches via Jellyfin iOS app → AirPlay to Apple TV
(Swiftfin can't join SyncPlay groups).
```

Add to `MEMORY.md`:

```markdown
- [Jellyfin watch-together](jellyfin-watch-together.md) — Jellyfin :8096 alongside Plex for SyncPlay; friends via Tailscale share; Den via iOS app + AirPlay (Swiftfin lacks SyncPlay)
```

- [ ] **Step 3: Present Den's manual checklist (final message of the run)**

The implementing agent cannot do these (Tailscale admin console + physical devices). Present verbatim:

1. **Tailscale sharing:** admin console → Machines → `synas` → Share → send invite to each friend's email. Friend installs Tailscale (free), accepts invite.
2. **Friends:** install the Jellyfin app (iOS/Android) or use a browser → server `http://100.75.249.0:8096` → log in (`friend1` / `watchparty-friend1-2026`, change password in profile).
3. **Den:** install the official **Jellyfin** iOS app (not Swiftfin — no SyncPlay) → same server → SyncPlay group via the group icon in the top bar → AirPlay to Apple TV.
4. **Acceptance test (spec §Verification 3–4):** with one friend off-LAN, start a movie in a SyncPlay group; have the **friend** (not Den) pause and seek — Den's stream must follow within ~1s.
