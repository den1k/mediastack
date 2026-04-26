# Replace Jellyfin with Plex

**Date:** 2026-04-25
**Status:** Approved (design phase)

## Goal

Disable Jellyfin and use Plex as the media server in its place. Jellyfin's configuration is preserved (commented out) so the swap can be reversed by toggling comments — same pattern already used for Synology vs local volume paths throughout `docker-compose.yml`.

## Non-Goals

- Run Plex and Jellyfin side-by-side.
- Install Plex outside Docker (loses Watchtower auto-updates).
- Build manual fallback paths for Plex Pass-only features (just document the limitation).
- Refactor unrelated parts of `monitor.py`, `setup.sh`, or `README.md`.

## Constraints and Decisions

| Decision | Choice | Reason |
|---|---|---|
| Disable strategy | Comment-out swap | User wants reversibility without keeping a second server running. |
| Plex install method | Docker (`lscr.io/linuxserver/plex:latest`) | Watchtower already auto-updates the rest of the stack; native Synology package has no auto-updates. |
| First-run setup | Prompt for `PLEX_CLAIM` in `setup.sh`; auto-extract server token afterward; let Plex auto-detect libraries; auto-wire Radarr/Sonarr "Connect → Plex" | Plex auto-detects libraries from mounted folders well, so the curl-driven library creation Jellyfin needed isn't worth porting. Keep the rest of the automation. |
| Network mode | Bridge on `mediastack` network (port 32400 exposed) | Consistency with the rest of the stack; `monitor.py` keeps using service-name DNS (`http://plex:32400`). DLNA/GDM discovery is slightly degraded but unimportant on a Synology LAN. |
| Token | Parse `PlexOnlineToken` from `Preferences.xml` after claim consumed | Only mechanism available without username/password. Same approach used by every Plex automation guide; works for `/library/sections/all/refresh` and Radarr/Sonarr Connect. |

## Architecture Overview

The Plex container replaces Jellyfin's role in the stack:

```
Telegram (Searcharr) → Radarr/Sonarr → qBittorrent (via Gluetun VPN)
                              ↓
                          /movies, /tv, /downloads (shared volumes)
                              ↓
                            Plex  ← monitor.py triggers /library/sections/all/refresh
                              ↓
                          Stream to clients
```

Health checks, milestone-driven library scans, and notification text in `monitor.py` and `bot.py` all switch from Jellyfin endpoints/strings to Plex equivalents. The Jellyfin service block in `docker-compose.yml` is commented out; the Jellyfin code paths in `monitor.py` are replaced (not commented) since dead Python in a small file is noise.

## Implementation

### 1. `docker-compose.yml`

**Add new `plex` service** (placed above the now-disabled Jellyfin block):

- Image: `lscr.io/linuxserver/plex:latest`
- Container name: `plex`
- Network: `mediastack` (bridge)
- Port: `32400:32400`
- Env: `PUID`, `PGID`, `TZ`, `VERSION=docker`, `PLEX_CLAIM=${PLEX_CLAIM}`
- Volumes (with the same Synology dual-path comment pattern used elsewhere):
  - `./config/plex:/config`
  - `./media/movies:/movies`
  - `./media/downloads:/downloads`
  - `./media/tv:/tv`
- Devices block for `/dev/dri:/dev/dri` left commented (parity with current Jellyfin block; HW transcode requires Plex Pass)
- Watchtower scope label: `com.centurylinklabs.watchtower.scope=mediastack`
- `restart: unless-stopped`

**Disable Jellyfin block:** comment out the entire `jellyfin:` service definition (lines ~191–227). Use `# ── DISABLED: replaced by Plex ──` markers above and below so the intent is clear.

**Update `monitor` service env:** comment out `JELLYFIN_URL`. Add:
```yaml
- PLEX_URL=http://plex:32400
- PLEX_TOKEN=${PLEX_TOKEN}
```

**Header comment** (line 3): `Radarr + qBittorrent (VPN) + Prowlarr + Jellyfin + Searcharr` → `Radarr + qBittorrent (VPN) + Prowlarr + Plex + Searcharr`.

### 2. `setup.sh`

**(a) Prompt for `PLEX_CLAIM`** in the same interactive `.env` block where Telegram tokens are prompted. If `PLEX_CLAIM` is already in `.env` (and non-empty), skip. Print `https://plex.tv/claim` and warn that the token expires in 4 minutes. Read user input, append `PLEX_CLAIM=...` to `.env`.

**(b) Replace `wait_for_service "Jellyfin"`** (line 81) with `wait_for_service "Plex" "http://localhost:32400/identity" 60`.

**(c) Replace the Jellyfin setup block** (lines ~715–805): no library auto-creation. Instead, after Plex is reachable on `/identity`, poll `Preferences.xml` for the server token:

```bash
PLEX_PREFS="./config/plex/Library/Application Support/Plex Media Server/Preferences.xml"
PLEX_TOKEN=""
for i in {1..30}; do
    if [ -f "$PLEX_PREFS" ]; then
        PLEX_TOKEN=$(grep -oE 'PlexOnlineToken="[^"]+"' "$PLEX_PREFS" | cut -d'"' -f2)
        [ -n "$PLEX_TOKEN" ] && break
    fi
    sleep 2
done
```

If `PLEX_TOKEN` is empty after the loop, print a non-fatal warning telling the user to fetch it from `Settings → Account` in the Plex UI and add `PLEX_TOKEN=...` to `.env` manually, then continue. If extracted, append `PLEX_TOKEN=$PLEX_TOKEN` to `.env` and `export` it.

**(d) Replace `add_jellyfin_connection`** (lines ~808–853) with `add_plex_connection`. Same POST-to-`/api/v3/notification` pattern, payload changed:
```json
{
  "name": "Plex",
  "implementation": "PlexServer",
  "configContract": "PlexServerSettings",
  "fields": [
    {"name": "host", "value": "plex"},
    {"name": "port", "value": 32400},
    {"name": "authToken", "value": "$PLEX_TOKEN"},
    {"name": "updateLibrary", "value": true}
  ]
}
```
Skip this step if `PLEX_TOKEN` is empty.

**(e) Telegram bot description + completion banner** (around lines 892, 895, 910, 958): replace `Jellyfin: http://...:8096` with `Plex: http://...:32400/web`.

### 3. `monitor/monitor.py`

**(a) Env vars** (lines 19–21): remove `JELLYFIN_URL`, `JELLYFIN_USER`, `JELLYFIN_PASS`. Add:
```python
PLEX_URL = os.environ.get("PLEX_URL", "http://plex:32400")
PLEX_TOKEN = os.environ.get("PLEX_TOKEN", "")
```
The `MEDIA_USER`/`MEDIA_PASS` env vars stay (still used by qBittorrent auth).

**(b) Replace `jellyfin_scan()`** (lines 40–63) with `plex_scan()`. Drop the `_jf_token` cache and the `/Users/AuthenticateByName` round-trip — Plex's library refresh is one unauthenticated GET with the token as a query param:
```python
def plex_scan():
    if not PLEX_TOKEN:
        log.warning("PLEX_TOKEN not set — skipping library scan")
        return
    try:
        url = f"{PLEX_URL}/library/sections/all/refresh?X-Plex-Token={PLEX_TOKEN}"
        urllib.request.urlopen(url, timeout=10)
        log.info("Plex library scan triggered")
    except Exception as e:
        log.error(f"Plex scan failed: {e}")
```

**(c) Rename call sites** (lines 167, 179, 200): `jellyfin_scan()` → `plex_scan()`.

**(d) Notification text** (lines 159, 161, 177, 198):
- `"You can start watching on Jellyfin..."` → `"You can start watching on Plex..."`
- `"• Jellyfin: http://{LOCAL_IP}:8096"` → `"• Plex: http://{LOCAL_IP}:32400/web"`
- `"playable on Jellyfin"` → `"playable on Plex"`
- `"Available on Jellyfin now."` → `"Available on Plex now."`

**(e) Health check** (lines 213, 239): replace `JELLYFIN_URL` line with `PLEX_URL` (same default as section (a)). Replace the `"Jellyfin": f"{JELLYFIN_URL}/System/Info/Public"` entry with `"Plex": f"{PLEX_URL}/identity"`.

### 4. `monitor/bot.py`

Same notification-text swap as `monitor.py` at lines 307, 317, 323. No structural changes.

### 5. `README.md`

Targeted swaps, no rewrite:

- **Line 3 tagline:** `stream on Jellyfin` → `stream on Plex`.
- **Line 23 architecture diagram:** `Watch on Jellyfin...` → `Watch on Plex...`.
- **Line 35 service table:** replace the Jellyfin row with a Plex row. Description: media server, port 32400. Note Plex Pass is required for hardware transcoding (this is a real downgrade vs Jellyfin's free QSV — call it out).
- **Line 111 mkdir command:** `jellyfin/cache` → `plex`.
- **Line 169 access table:** `Jellyfin | http://<nas-ip>:8096` → `Plex | http://<nas-ip>:32400/web`.
- **New short paragraph in the first-run section:** explain that `setup.sh` will prompt for a `PLEX_CLAIM` token, link to https://plex.tv/claim, note the 4-minute expiry, and mention that libraries auto-detect from mounted volumes.
- **Line ~227 hardware transcoding section:** rewrite to call out the Plex Pass requirement up front; keep the `/dev/dri` device line as the same enable-step.
- **Line 310 troubleshooting row:** `Jellyfin not showing movie` → `Plex not showing movie`. Update the path: `Settings → Manage → Libraries → Scan Library Files`.

## Failure Modes

| Failure | Behavior |
|---|---|
| `PLEX_CLAIM` expired or invalid before Plex starts | Plex starts but never gets a token; `Preferences.xml` extraction returns empty after 60s; setup.sh prints non-fatal warning and continues; user adds token manually. |
| `PLEX_TOKEN` missing in `monitor`'s env | `plex_scan()` logs warning and skips; health check still works (no token needed for `/identity`); milestone Telegram notifications still fire (they don't depend on the scan). |
| Plex container unhealthy | Health check reports `Plex is down!` to Telegram (same mechanism as Jellyfin used). |
| Radarr/Sonarr Plex connection fails (e.g. token wrong) | `setup.sh` `add_plex_connection` returns a non-200; warn but don't abort. |

## Testing Plan

Manual on local machine:

1. Wipe `./config/plex` and remove `PLEX_CLAIM`/`PLEX_TOKEN` from `.env`.
2. Get a fresh claim from https://plex.tv/claim.
3. Run `setup.sh`. Verify it prompts for the claim, Plex starts, `/identity` responds, `PLEX_TOKEN` is auto-written to `.env`, Radarr + Sonarr both show a Plex connection in `Settings → Connect`.
4. Add a movie via Radarr (or trigger qBittorrent download manually). Confirm Telegram notifications mention "Plex" and that `monitor` logs show `Plex library scan triggered` at start, 5%, and complete.
5. Verify the movie appears in Plex's web UI at `:32400/web` after the scan.
6. Stop the Plex container; within 30s the Telegram health-down alert should fire mentioning "Plex".
7. Toggle the comment-out: re-enable Jellyfin, comment Plex. Confirm nothing in `monitor.py`'s active code path tries to call Plex (it just relies on env vars, so swapping back means re-adding `JELLYFIN_URL` etc. — call this out as the "to revert" operation).

## Open Questions

None at design time. The only judgment call deferred to implementation is the exact wording of the README's Plex Pass note, which the implementation plan can finalize.
