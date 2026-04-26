# Plex Replaces Jellyfin — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace Jellyfin with Plex as the media server, using a comment-out swap for reversibility. Plex runs in Docker on the `mediastack` bridge network; `setup.sh` prompts for a one-time `PLEX_CLAIM` token and auto-extracts the persistent server token from `Preferences.xml`; `monitor.py` triggers library scans via the Plex API on download milestones.

**Architecture:** Add a new `plex` service to `docker-compose.yml` and comment out the existing `jellyfin` block. Replace Jellyfin code paths in `monitor/monitor.py` and notification text in `monitor/bot.py`. Restructure `setup.sh` step 8 to handle Plex's claim-token flow (interactive prompt → wait for `/identity` → poll `Preferences.xml` for the server token → wire Radarr/Sonarr "Connect → Plex"). Targeted README swaps.

**Tech Stack:** Docker Compose, Bash, Python 3 (stdlib only — `urllib.request`, `os`, `time`, `json`, `logging`), Plex Media Server (LinuxServer.io image), Radarr/Sonarr Connect API (`PlexServer` connector).

**Spec:** `docs/superpowers/specs/2026-04-25-plex-replaces-jellyfin-design.md`

**Verification approach:** This repo has no automated test suite. Each task verifies via static checks (`docker compose config`, `python3 -m py_compile`, `bash -n`) plus visual diff inspection. The final task is a manual smoke test the user runs against a real Plex claim on their actual environment.

---

## Task 1: Update `.env.example`

**Files:**
- Modify: `.env.example`

- [ ] **Step 1: Update the shared-credentials comment**

Find the line (around line 41):
```
# --- Service Login (shared across qBittorrent, Radarr, Prowlarr, Jellyfin) ---
```
Replace with:
```
# --- Service Login (shared across qBittorrent, Radarr, Prowlarr) ---
```
(Plex auth is via plex.tv account, not `MEDIA_USER`/`MEDIA_PASS`, so it's no longer in the shared list.)

- [ ] **Step 2: Add Plex section after the `RADARR_API_KEY` line**

Append this block to `.env.example` (placement: right after `RADARR_API_KEY=`, before any other section):

```
# --- Plex Media Server ---
# Get a fresh claim token from https://plex.tv/claim (expires after 4 minutes!)
# setup.sh will prompt for this if it's empty when you run the script.
PLEX_CLAIM=
# Auto-filled by setup.sh from Preferences.xml after Plex consumes the claim
PLEX_TOKEN=
```

- [ ] **Step 3: Verify file is still valid shell-style key=value**

Run: `grep -E '^[A-Z_]+=' .env.example | wc -l`
Expected: a positive integer (count of variable lines, no parsing errors). Then visually skim the file to confirm no broken sections.

- [ ] **Step 4: Commit**

```bash
git add .env.example
git commit -m "Add PLEX_CLAIM and PLEX_TOKEN to .env.example"
```

---

## Task 2: Add Plex service to `docker-compose.yml`, disable Jellyfin

**Files:**
- Modify: `docker-compose.yml`

- [ ] **Step 1: Update the header comment (line 3)**

Find:
```yaml
# Radarr + qBittorrent (VPN) + Prowlarr + Jellyfin + Searcharr (Telegram)
```
Replace with:
```yaml
# Radarr + qBittorrent (VPN) + Prowlarr + Plex + Searcharr (Telegram)
```

- [ ] **Step 2: Insert the Plex service block immediately above the existing Jellyfin block**

Find the line `  # JELLYFIN — Media Server` (around line 192). Insert this complete block *above* the `# ===== JELLYFIN =====` separator line:

```yaml
  # ===========================================================================
  # PLEX — Media Server
  # WebUI: http://<host>:32400/web
  # First-run requires a PLEX_CLAIM token from https://plex.tv/claim (4-min expiry).
  # setup.sh prompts for this and auto-extracts the server token afterward.
  # ===========================================================================
  plex:
    image: lscr.io/linuxserver/plex:latest
    container_name: plex
    environment:
      - PUID=${PUID}
      - PGID=${PGID}
      - TZ=${TZ}
      - VERSION=docker
      - PLEX_CLAIM=${PLEX_CLAIM}
    ports:
      - "32400:32400"
    volumes:
      # ── LOCAL TESTING ──
      - ./config/plex:/config
      - ./media/movies:/movies
      - ./media/downloads:/downloads
      - ./media/tv:/tv
      # ── SYNOLOGY: uncomment below, comment above ──
      # - /volume1/docker/mediastack/config/plex:/config
      # - /volume1/media/movies:/movies
      # - /volume1/media/downloads:/downloads
      # - /volume1/media/tv:/tv
    # Uncomment for Intel Quick Sync hardware transcoding (requires Plex Pass):
    # devices:
    #   - /dev/dri:/dev/dri
    networks:
      - mediastack
    labels:
      - "com.centurylinklabs.watchtower.scope=mediastack"
    restart: unless-stopped

```

- [ ] **Step 3: Comment out the existing Jellyfin service block**

Find the Jellyfin block (starts at the `# JELLYFIN — Media Server` separator, ends at its `restart: unless-stopped` line, around lines 191–227). Wrap and comment it like so:

Replace these lines:
```yaml
  # ===========================================================================
  # JELLYFIN — Media Server
  # WebUI: http://<host>:8096
  # ===========================================================================
  jellyfin:
    image: jellyfin/jellyfin:latest
    container_name: jellyfin
    environment:
      - PUID=${PUID}
      - PGID=${PGID}
      - TZ=${TZ}
    ports:
      - "8096:8096"
      # Optional: DLNA discovery (requires host network or these ports)
      # - "7359:7359/udp"
      # - "1900:1900/udp"
    volumes:
      # ── LOCAL TESTING ──
      - ./config/jellyfin:/config
      - ./config/jellyfin/cache:/cache
      - ./media/movies:/media/movies
      - ./media/downloads:/media/downloads
      - ./media/tv:/media/tv
      # ── SYNOLOGY: uncomment below, comment above ──
      # - /volume1/docker/mediastack/config/jellyfin:/config
      # - /volume1/docker/mediastack/config/jellyfin/cache:/cache
      # - /volume1/media/movies:/media/movies
      # - /volume1/media/downloads:/media/downloads
      # - /volume1/media/tv:/media/tv
    # Uncomment for Intel Quick Sync hardware transcoding on Synology DS220+:
    # devices:
    #   - /dev/dri:/dev/dri
    networks:
      - mediastack
    labels:
      - "com.centurylinklabs.watchtower.scope=mediastack"
    restart: unless-stopped
```

with these lines (every line of the original block prefixed with `# `, wrapped in `DISABLED` markers):

```yaml
  # ── DISABLED: replaced by Plex (uncomment to revert) ──
  # # ===========================================================================
  # # JELLYFIN — Media Server
  # # WebUI: http://<host>:8096
  # # ===========================================================================
  # jellyfin:
  #   image: jellyfin/jellyfin:latest
  #   container_name: jellyfin
  #   environment:
  #     - PUID=${PUID}
  #     - PGID=${PGID}
  #     - TZ=${TZ}
  #   ports:
  #     - "8096:8096"
  #     # Optional: DLNA discovery (requires host network or these ports)
  #     # - "7359:7359/udp"
  #     # - "1900:1900/udp"
  #   volumes:
  #     # ── LOCAL TESTING ──
  #     - ./config/jellyfin:/config
  #     - ./config/jellyfin/cache:/cache
  #     - ./media/movies:/media/movies
  #     - ./media/downloads:/media/downloads
  #     - ./media/tv:/media/tv
  #     # ── SYNOLOGY: uncomment below, comment above ──
  #     # - /volume1/docker/mediastack/config/jellyfin:/config
  #     # - /volume1/docker/mediastack/config/jellyfin/cache:/cache
  #     # - /volume1/media/movies:/media/movies
  #     # - /volume1/media/downloads:/media/downloads
  #     # - /volume1/media/tv:/media/tv
  #   # Uncomment for Intel Quick Sync hardware transcoding on Synology DS220+:
  #   # devices:
  #   #   - /dev/dri:/dev/dri
  #   networks:
  #     - mediastack
  #   labels:
  #     - "com.centurylinklabs.watchtower.scope=mediastack"
  #   restart: unless-stopped
  # ── /DISABLED ──
```

- [ ] **Step 4: Update the `monitor` service env vars**

Find this block in the `monitor` service (around lines 273–276):
```yaml
      - JELLYFIN_URL=http://jellyfin:8096
      - MEDIA_USER=${MEDIA_USER:-admin}
      - MEDIA_PASS=${MEDIA_PASS:-mediastack2026}
```

Replace with:
```yaml
      # - JELLYFIN_URL=http://jellyfin:8096  # disabled: replaced by Plex
      - PLEX_URL=http://plex:32400
      - PLEX_TOKEN=${PLEX_TOKEN}
      - MEDIA_USER=${MEDIA_USER:-admin}
      - MEDIA_PASS=${MEDIA_PASS:-mediastack2026}
```

(`MEDIA_USER`/`MEDIA_PASS` stay — qBittorrent auth still uses them.)

- [ ] **Step 5: Validate compose file syntax**

Run: `docker compose config --quiet`
Expected: exit code 0, no output. If it errors, fix YAML indentation issues. Note: this requires `.env` to exist with the variables it references; if you get "variable not set" warnings for `PLEX_CLAIM`/`PLEX_TOKEN`, that's expected at this stage and fine — `--quiet` only fails on schema errors, not missing variables.

If `.env` doesn't exist, create a minimal one for validation only:
```bash
[ -f .env ] || cp .env.example .env
docker compose config --quiet
```

- [ ] **Step 6: Verify Plex service is in the parsed config and Jellyfin is not**

Run:
```bash
docker compose config | grep -E '^  (plex|jellyfin):'
```
Expected output (one line only):
```
  plex:
```

- [ ] **Step 7: Commit**

```bash
git add docker-compose.yml
git commit -m "Add Plex service, comment out Jellyfin block"
```

---

## Task 3: Replace Jellyfin code in `monitor/monitor.py`

**Files:**
- Modify: `monitor/monitor.py`

- [ ] **Step 1: Replace the env-var declarations at the top of the file**

Find lines 19–21:
```python
JELLYFIN_URL = os.environ.get("JELLYFIN_URL", "http://jellyfin:8096")
JELLYFIN_USER = os.environ.get("MEDIA_USER", "admin")
JELLYFIN_PASS = os.environ.get("MEDIA_PASS", "mediastack2026")
```

Replace with:
```python
PLEX_URL = os.environ.get("PLEX_URL", "http://plex:32400")
PLEX_TOKEN = os.environ.get("PLEX_TOKEN", "")
```

- [ ] **Step 2: Replace `jellyfin_scan()` with `plex_scan()`**

Find this entire block (lines 40–63 — the `_jf_token = None` line plus the `def jellyfin_scan(): ...` function and trailing blank lines):

```python
_jf_token = None

def jellyfin_scan():
    """Trigger a Jellyfin library scan."""
    global _jf_token
    try:
        # Auth if needed
        if not _jf_token:
            data = json.dumps({"Username": JELLYFIN_USER, "Pw": JELLYFIN_PASS}).encode()
            req = urllib.request.Request(
                f"{JELLYFIN_URL}/Users/AuthenticateByName", data=data,
                headers={"Content-Type": "application/json",
                         "X-Emby-Authorization": 'MediaBrowser Client="Monitor", Device="CLI", DeviceId="monitor1", Version="1.0"'})
            resp = urllib.request.urlopen(req, timeout=10)
            _jf_token = json.loads(resp.read())["AccessToken"]

        req = urllib.request.Request(
            f"{JELLYFIN_URL}/Library/Refresh", method="POST",
            headers={"X-Emby-Authorization": f'MediaBrowser Client="Monitor", Device="CLI", DeviceId="monitor1", Version="1.0", Token="{_jf_token}"'})
        urllib.request.urlopen(req, timeout=10)
        log.info("Jellyfin library scan triggered")
    except Exception as e:
        _jf_token = None  # re-auth next time
        log.error(f"Jellyfin scan failed: {e}")
```

Replace with:
```python
def plex_scan():
    """Trigger a Plex library scan (refreshes all sections)."""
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

- [ ] **Step 3: Rename the three `jellyfin_scan()` call sites to `plex_scan()`**

Find each of these three `jellyfin_scan()` calls (lines 167, 179, 200) and rename to `plex_scan()`. Easiest approach:
```bash
sed -i.bak 's/jellyfin_scan()/plex_scan()/g' monitor/monitor.py && rm monitor/monitor.py.bak
```

- [ ] **Step 4: Update the "Download started" notification text**

Find this block (around lines 154–165):
```python
            send_telegram(
                f"📥 <b>Download started</b>\n\n"
                f"🎬 {name}\n"
                f"💾 {size}\n\n"
                f"You can start watching on Jellyfin once enough has downloaded.\n\n"
                f"<b>Services:</b>\n"
                f"• Jellyfin: http://{LOCAL_IP}:8096\n"
                f"• Radarr: http://{LOCAL_IP}:7878\n"
                f"• Sonarr: http://{LOCAL_IP}:8989\n"
                f"• qBittorrent: http://{LOCAL_IP}:8080\n"
                f"• Prowlarr: http://{LOCAL_IP}:9696")
```

Replace the two Jellyfin-bearing lines:
- `f"You can start watching on Jellyfin once enough has downloaded.\n\n"` → `f"You can start watching on Plex once enough has downloaded.\n\n"`
- `f"• Jellyfin: http://{LOCAL_IP}:8096\n"` → `f"• Plex: http://{LOCAL_IP}:32400/web\n"`

- [ ] **Step 5: Update the "Ready to stream" notification text (around line 177)**

Find:
```python
                f"The movie should now be playable on Jellyfin.")
```
Replace with:
```python
                f"The movie should now be playable on Plex.")
```

- [ ] **Step 6: Update the "Download complete" notification text (around line 198)**

Find:
```python
                f"Available on Jellyfin now.")
```
Replace with:
```python
                f"Available on Plex now.")
```

- [ ] **Step 7: Update the second `JELLYFIN_URL` declaration in the health-check section**

Find line 213 (in the `# ── Health Checker ──` section):
```python
JELLYFIN_URL = os.environ.get("JELLYFIN_URL", "http://jellyfin:8096")
```
Delete this line entirely. (`PLEX_URL` is already defined at the top of the file from Step 1, and the health checks section reads it.)

- [ ] **Step 8: Update the health check map**

Find line 239 (inside `check_health()`):
```python
        "Jellyfin": f"{JELLYFIN_URL}/System/Info/Public",
```
Replace with:
```python
        "Plex": f"{PLEX_URL}/identity",
```

- [ ] **Step 9: Verify Python syntax**

Run: `python3 -m py_compile monitor/monitor.py`
Expected: exit code 0, no output. If it errors, fix the syntax issues it reports.

- [ ] **Step 10: Verify no Jellyfin references remain in monitor.py**

Run: `grep -n -i jellyfin monitor/monitor.py`
Expected: no output (exit code 1).

- [ ] **Step 11: Verify the new Plex code is in place**

Run: `grep -n -E 'PLEX_URL|PLEX_TOKEN|plex_scan' monitor/monitor.py`
Expected output (line numbers will vary, but you should see at least these references):
- Two lines defining `PLEX_URL` and `PLEX_TOKEN` at the top
- `def plex_scan():`
- Three `plex_scan()` call sites
- One `"Plex": f"{PLEX_URL}/identity"` line

- [ ] **Step 12: Commit**

```bash
git add monitor/monitor.py
git commit -m "Replace Jellyfin scan/health/text with Plex in monitor.py"
```

---

## Task 4: ~~Update notification text in `monitor/bot.py`~~ — REMOVED

**This task was removed during execution.** Discovery: `monitor/bot.py` is in `.gitignore` (line 12) and is not copied by `monitor/Dockerfile` (only `monitor.py` is). The file is local-only — likely an experimental/alternate version on the developer's machine, not part of the deployed system. No git changes are needed. Skip this task entirely.

**Original (now-skipped) instructions kept below for historical record:**

**Files:**
- Modify: `monitor/bot.py`

- [ ] **Step 1: Read the three Jellyfin-bearing lines and verify exact context**

Run: `grep -n -i jellyfin monitor/bot.py`
Expected: three matches at lines 307, 317, 323 (line numbers may shift slightly).

- [ ] **Step 2: Update each line in turn**

Line ~307: find `f"You can start watching on Jellyfin once enough has downloaded.")` and replace `Jellyfin` with `Plex`.

Line ~317: find `f"The movie should now be playable on Jellyfin.")` and replace `Jellyfin` with `Plex`.

Line ~323: find `f"✅ <b>Download complete</b>\n\n🎬 {name}\n💾 {size}\n\nAvailable on Jellyfin now."` and replace `Jellyfin` with `Plex`.

Easiest one-shot:
```bash
sed -i.bak 's/Jellyfin/Plex/g' monitor/bot.py && rm monitor/bot.py.bak
```

- [ ] **Step 3: Verify Python syntax and no Jellyfin references remain**

Run:
```bash
python3 -m py_compile monitor/bot.py && grep -i jellyfin monitor/bot.py
```
Expected: `py_compile` succeeds (exit 0, no output); `grep` returns no output (exit 1). The combined exit code will reflect grep's exit code (1) — that's the success signal here.

- [ ] **Step 4: Commit**

```bash
git add monitor/bot.py
git commit -m "Swap Jellyfin → Plex in bot.py notification text"
```

---

## Task 5: Replace the Jellyfin section of `setup.sh` with the Plex equivalent

**Files:**
- Modify: `setup.sh`

This is the largest task. It has six sub-edits and ends with a single commit.

- [ ] **Step 1: Add the `PLEX_CLAIM` interactive prompt early in the script**

Find this block (around lines 49–52):
```bash
# Defaults — all services use MEDIA_USER/MEDIA_PASS
MEDIA_USER="${MEDIA_USER:-admin}"
MEDIA_PASS="${MEDIA_PASS:-mediastack2026}"
TELEGRAM_CHAT_ID="${TELEGRAM_CHAT_ID:-}"
```

Insert this block immediately after it:
```bash

# ─────────────────────────────────────────────
# Plex claim token — interactive prompt if missing
# ─────────────────────────────────────────────
PLEX_CLAIM="${PLEX_CLAIM:-}"
if [ -z "$PLEX_CLAIM" ]; then
    echo ""
    warn "PLEX_CLAIM is not set in .env"
    echo "  Get a fresh claim token from: https://plex.tv/claim"
    echo "  (Token expires 4 minutes after generation — do this now.)"
    echo ""
    read -r -p "  Paste your claim token (or press Enter to skip Plex setup): " PLEX_CLAIM
    if [ -n "$PLEX_CLAIM" ]; then
        # Persist to .env so docker compose picks it up on next up
        if grep -q '^PLEX_CLAIM=' "$SCRIPT_DIR/.env"; then
            sed -i.bak "s|^PLEX_CLAIM=.*|PLEX_CLAIM=$PLEX_CLAIM|" "$SCRIPT_DIR/.env" && rm "$SCRIPT_DIR/.env.bak"
        else
            echo "PLEX_CLAIM=$PLEX_CLAIM" >> "$SCRIPT_DIR/.env"
        fi
        export PLEX_CLAIM
        log "PLEX_CLAIM saved to .env — recreating Plex to consume the claim..."
        docker compose up -d --force-recreate plex >/dev/null 2>&1 || true
    fi
fi
```

(Note: this prompt only fires on first run. On re-runs, `PLEX_CLAIM` will already be in `.env` — the script proceeds without prompting. The claim token gets consumed by Plex on first startup; afterward it's inert but harmless.)

- [ ] **Step 2: Replace the `wait_for_service "Jellyfin"` line**

Find line 81:
```bash
wait_for_service "Jellyfin"    "http://localhost:8096" 30
```

Replace with:
```bash
wait_for_service "Plex"        "http://localhost:32400/identity" 60
```

(60 attempts × 2s = 120s, generous because Plex first-launch can take longer than Jellyfin.)

- [ ] **Step 3: Replace the entire Jellyfin setup block (lines ~714–854)**

Find the block that starts with:
```bash
# ─────────────────────────────────────────────
# 8. Jellyfin — Complete setup wizard + add library
# ─────────────────────────────────────────────
```
and ends with the closing `fi` of the `if [ -n "$JF_API_KEY" ]; then` block, just before:
```bash
# ─────────────────────────────────────────────
# 9. Restart Searcharr + Monitor
# ─────────────────────────────────────────────
```

Delete that entire block (sections "8" and "8b" in the current script).

Replace it with this new block:

```bash
# ─────────────────────────────────────────────
# 8. Plex — Extract server token from Preferences.xml
# ─────────────────────────────────────────────
echo ""
info "Configuring Plex..."

PLEX_PREFS="$SCRIPT_DIR/config/plex/Library/Application Support/Plex Media Server/Preferences.xml"
PLEX_TOKEN="${PLEX_TOKEN:-}"

if [ -z "$PLEX_TOKEN" ]; then
    info "Waiting for Plex to consume claim and write Preferences.xml..."
    for _try in $(seq 1 30); do
        if [ -f "$PLEX_PREFS" ]; then
            PLEX_TOKEN=$(grep -oE 'PlexOnlineToken="[^"]+"' "$PLEX_PREFS" | cut -d'"' -f2 || true)
            [ -n "$PLEX_TOKEN" ] && break
        fi
        sleep 2
    done

    if [ -n "$PLEX_TOKEN" ]; then
        # Persist to .env
        if grep -q '^PLEX_TOKEN=' "$SCRIPT_DIR/.env"; then
            sed -i.bak "s|^PLEX_TOKEN=.*|PLEX_TOKEN=$PLEX_TOKEN|" "$SCRIPT_DIR/.env" && rm "$SCRIPT_DIR/.env.bak"
        else
            echo "PLEX_TOKEN=$PLEX_TOKEN" >> "$SCRIPT_DIR/.env"
        fi
        export PLEX_TOKEN
        log "Plex → server token extracted and saved to .env"
    else
        warn "Plex → could not extract server token after 60s"
        warn "  Get it from Settings → Account in the Plex web UI (http://localhost:32400/web)"
        warn "  and add PLEX_TOKEN=... to .env, then re-run setup.sh"
    fi
else
    log "Plex → token already in .env (skipped extraction)"
fi

# Plex auto-detects libraries from mounted /movies, /tv, /downloads on first launch.
# No library setup needed here.

# ─────────────────────────────────────────────
# 8b. Connect Radarr + Sonarr to Plex (auto library scan on import/delete)
# ─────────────────────────────────────────────
if [ -n "$PLEX_TOKEN" ]; then
    add_plex_connection() {
        local svc_name="$1" svc_port="$2" svc_key="$3"
        EXISTING_PLEX=$(curl -s "http://localhost:$svc_port/api/v3/notification" \
            -H "X-Api-Key: $svc_key" | python3 -c "
import sys,json
print(len([n for n in json.load(sys.stdin) if n['implementation'] == 'PlexServer']))
" 2>/dev/null)
        if [ "$EXISTING_PLEX" = "0" ]; then
            curl -s -X POST "http://localhost:$svc_port/api/v3/notification" \
                -H "X-Api-Key: $svc_key" \
                -H "Content-Type: application/json" \
                -d "{
                    \"name\": \"Plex\",
                    \"implementation\": \"PlexServer\",
                    \"configContract\": \"PlexServerSettings\",
                    \"onDownload\": true,
                    \"onUpgrade\": true,
                    \"onMovieDelete\": true,
                    \"onMovieFileDelete\": true,
                    \"onSeriesDelete\": true,
                    \"onEpisodeFileDelete\": true,
                    \"fields\": [
                        {\"name\": \"host\", \"value\": \"plex\"},
                        {\"name\": \"port\", \"value\": 32400},
                        {\"name\": \"useSsl\", \"value\": false},
                        {\"name\": \"authToken\", \"value\": \"$PLEX_TOKEN\"},
                        {\"name\": \"updateLibrary\", \"value\": true}
                    ]
                }" >/dev/null
            log "$svc_name → Plex library sync enabled"
        else
            log "$svc_name → Plex already connected (skipped)"
        fi
    }
    add_plex_connection "Radarr" "7878" "$RADARR_KEY"
    add_plex_connection "Sonarr" "8989" "$SONARR_KEY"
else
    warn "Skipping Radarr/Sonarr → Plex wiring (no PLEX_TOKEN)"
fi
```

- [ ] **Step 4: Update the Telegram bot description (around line 892)**

Find:
```
- Jellyfin: http://${LOCAL_IP_DESC}:8096
```
inside the `setMyDescription` curl block. Replace with:
```
- Plex: http://${LOCAL_IP_DESC}:32400/web
```

- [ ] **Step 5: Update the Telegram short description (around line 895)**

Find:
```
"short_description": "Movies & TV. Jellyfin ${LOCAL_IP_DESC}:8096 | Radarr :7878 | Sonarr :8989 | qBit :8080"
```
Replace with:
```
"short_description": "Movies & TV. Plex ${LOCAL_IP_DESC}:32400 | Radarr :7878 | Sonarr :8989 | qBit :8080"
```

- [ ] **Step 6: Update the Telegram startup message (around line 910)**

Find:
```bash
        MSG="${MSG}• Jellyfin: http://${LOCAL_IP}:8096\n"
```
Replace with:
```bash
        MSG="${MSG}• Plex: http://${LOCAL_IP}:32400/web\n"
```

- [ ] **Step 7: Update the completion banner (around line 958)**

Find:
```bash
echo "    Jellyfin:     http://localhost:8096"
```
Replace with:
```bash
echo "    Plex:         http://localhost:32400/web"
```

- [ ] **Step 8: Verify shell syntax**

Run: `bash -n setup.sh`
Expected: exit code 0, no output. If it errors, fix the line it reports.

- [ ] **Step 9: Verify no Jellyfin references remain in setup.sh**

Run: `grep -n -i jellyfin setup.sh`
Expected: no output (exit code 1).

- [ ] **Step 10: Verify the Plex flow is in place**

Run: `grep -n -E 'PLEX_CLAIM|PLEX_TOKEN|PlexOnlineToken|add_plex_connection|wait_for_service "Plex"' setup.sh`
Expected: at least 6 matches showing the prompt, the wait, the extraction, and the connector function.

- [ ] **Step 11: Commit**

```bash
git add setup.sh
git commit -m "Replace Jellyfin setup flow with Plex (claim + token extraction + connect)"
```

---

## Task 6: Update `README.md`

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Update the tagline (line 3)**

Find:
```
Text a movie title on Telegram → auto-download via VPN → stream on Jellyfin.
```
Replace with:
```
Text a movie title on Telegram → auto-download via VPN → stream on Plex.
```

- [ ] **Step 2: Update the architecture diagram (line 23)**

Find:
```
  └─→ Watch on Jellyfin (even while downloading — sequential download)
```
Replace with:
```
  └─→ Watch on Plex (even while downloading — sequential download)
```

- [ ] **Step 3: Replace the Jellyfin row in the services table (line 35)**

Find:
```
| **Jellyfin** | Media server for streaming. Movies and TV shows playable while still downloading (sequential download). Direct play preferred, optional Intel Quick Sync transcoding. | 8096 |
```
Replace with:
```
| **Plex** | Media server for streaming. Movies and TV shows playable while still downloading (sequential download). Direct play preferred. Hardware transcoding requires **Plex Pass** (Jellyfin offered this free — see Hardware Transcoding section). | 32400 |
```

- [ ] **Step 4: Add a first-run paragraph in Quick Start**

Find this block (around lines 48–58):
```
### Quick Start

\`\`\`bash
cp .env.example .env
# Edit .env with your values

docker compose up -d --build
./setup.sh
\`\`\`

The setup script configures everything automatically and is idempotent (safe to re-run).
```

Replace with:
```
### Quick Start

\`\`\`bash
cp .env.example .env
# Edit .env with your values

docker compose up -d --build
./setup.sh
\`\`\`

The setup script configures everything automatically and is idempotent (safe to re-run).

**First-run note for Plex:** `setup.sh` will prompt you for a `PLEX_CLAIM` token. Get one from https://plex.tv/claim **right before running the script** — the token expires 4 minutes after you generate it. After Plex consumes the claim, `setup.sh` automatically extracts the persistent server token from `Preferences.xml` and writes it to `.env` as `PLEX_TOKEN` (used by the monitor for library scans and by Radarr/Sonarr for Connect notifications). Plex auto-detects your Movies, TV, and Downloads libraries from the mounted volumes — no manual library setup needed.
```

- [ ] **Step 5: Update the mkdir command (line 111)**

Find:
```bash
mkdir -p $VOLUME/docker/mediastack/config/{gluetun,qbittorrent,radarr,prowlarr,jellyfin/cache,searcharr/data,searcharr/logs}
```
Replace with:
```bash
mkdir -p $VOLUME/docker/mediastack/config/{gluetun,qbittorrent,radarr,prowlarr,plex,searcharr/data,searcharr/logs}
```

- [ ] **Step 6: Update the access table (line 169)**

Find:
```
| Jellyfin | `http://<nas-ip>:8096` |
```
Replace with:
```
| Plex | `http://<nas-ip>:32400/web` |
```

- [ ] **Step 7: Update the Watchtower note (line 216)**

Find:
```
Note: Watchtower handles Docker image updates (Radarr, Jellyfin, etc.) automatically every Sunday at 4 AM.
```
Replace with:
```
Note: Watchtower handles Docker image updates (Radarr, Plex, etc.) automatically every Sunday at 4 AM.
```

- [ ] **Step 8: Rewrite the Hardware Transcoding section (lines 218–228)**

Find:
```
### Hardware Transcoding (Optional)

The DS220+ has Intel Celeron J4025 with Quick Sync. To enable:

1. Uncomment in `docker-compose.yml`:
   \`\`\`yaml
   devices:
     - /dev/dri:/dev/dri
   \`\`\`
2. In Jellyfin → Dashboard → Playback → Transcoding: select VAAPI or QSV
3. Restart Jellyfin
```

Replace with:
```
### Hardware Transcoding (Optional, requires Plex Pass)

Plex gates hardware transcoding behind a paid Plex Pass subscription. Without Plex Pass, transcoding falls back to CPU (still works on the DS220+'s Celeron J4025 for one or two 1080p streams). With Plex Pass:

1. Uncomment in `docker-compose.yml` (under the `plex` service):
   \`\`\`yaml
   devices:
     - /dev/dri:/dev/dri
   \`\`\`
2. In Plex → Settings → Transcoder: enable "Use hardware acceleration when available"
3. Restart Plex (`docker compose restart plex`)

If you don't have Plex Pass and need free hardware transcoding, swap back to Jellyfin by reversing the comment-out in `docker-compose.yml` (the disabled Jellyfin block has the same `/dev/dri` device line).
```

- [ ] **Step 9: Update the troubleshooting row (line 310)**

Find:
```
| Jellyfin not showing movie | Trigger library scan: Dashboard → Libraries → Scan All. File may still be downloading. |
```
Replace with:
```
| Plex not showing movie | Trigger library scan: Settings → Manage → Libraries → Scan Library Files. File may still be downloading. |
```

- [ ] **Step 10: Verify no stale Jellyfin references remain**

Run: `grep -n -i jellyfin README.md`
Expected: at most one match — the "swap back to Jellyfin" sentence in the Hardware Transcoding section (intentional, since the Jellyfin block stays in `docker-compose.yml` commented out as a fallback). If you see other matches, address them.

- [ ] **Step 11: Verify Plex is mentioned in the right places**

Run: `grep -n -i plex README.md | wc -l`
Expected: at least 8 matches (tagline, diagram, services table, first-run paragraph, access table, transcoding section, troubleshooting, and the swap-back sentence).

- [ ] **Step 12: Commit**

```bash
git add README.md
git commit -m "Update README to reflect Plex replacing Jellyfin"
```

---

## Task 7: Manual smoke test (user-run, on real environment)

**Files:** None modified — this task verifies the integrated stack works end-to-end. The user runs this on their actual machine (Mac for local, Synology for production) with a real Plex claim.

- [ ] **Step 1: Reset Plex config to test the cold-start path**

```bash
docker compose down plex
rm -rf ./config/plex
sed -i.bak '/^PLEX_CLAIM=/d; /^PLEX_TOKEN=/d' .env && rm .env.bak
echo "PLEX_CLAIM=" >> .env
echo "PLEX_TOKEN=" >> .env
```

- [ ] **Step 2: Get a fresh claim token**

Open https://plex.tv/claim in your browser, sign in, and copy the `claim-xxxxxxxxxxxxxxxx` token. **The next two steps must complete within 4 minutes of generating the token.**

- [ ] **Step 3: Bring up Plex (without the token — to verify the prompt fires)**

Run: `docker compose up -d --build`
Expected: containers start. Plex container will be up but the claim won't yet be consumed because `PLEX_CLAIM` is empty in `.env`.

- [ ] **Step 4: Run setup.sh and paste the claim token when prompted**

Run: `./setup.sh`

Expected:
- Script prints: `[!] PLEX_CLAIM is not set in .env`
- Pastes claim token at the prompt
- Logs: `PLEX_CLAIM saved to .env`, then `Waiting for Plex to consume claim and write Preferences.xml...`
- Within ~30s: `Plex → server token extracted and saved to .env`
- Then: `Radarr → Plex library sync enabled` and `Sonarr → Plex library sync enabled`
- Final completion banner shows `Plex:         http://localhost:32400/web`

- [ ] **Step 5: Verify `.env` was populated**

Run: `grep -E '^PLEX_(CLAIM|TOKEN)=' .env`
Expected: both lines present and non-empty.

- [ ] **Step 6: Verify Plex web UI is reachable and libraries auto-detected**

Open `http://localhost:32400/web` in a browser. Expected:
- Plex sign-in completes (you're signed in as the account that issued the claim).
- Movies, TV Shows, Downloads libraries appear in the sidebar within a minute or two (Plex auto-creates them from the mounted volumes).

- [ ] **Step 7: Verify Radarr → Plex connection**

Open `http://localhost:7878` → Settings → Connect. Expected: a "Plex" entry exists, with `host=plex`, `port=32400`, "Update Library" enabled.

Same check for Sonarr at `http://localhost:8989`.

- [ ] **Step 8: Trigger a download and verify monitor.py talks to Plex**

Either via the Telegram bot (`/movie <title>`) or by manually adding a movie in Radarr.

Watch monitor logs:
```bash
docker compose logs -f monitor
```

Expected log lines as the download progresses:
- `Plex library scan triggered` at download start
- `Plex library scan triggered` again when crossing 5%
- `Plex library scan triggered` once more on completion

Telegram messages should mention "Plex" (not "Jellyfin") and include the URL `http://<ip>:32400/web`.

- [ ] **Step 9: Verify health-check failure path**

Run: `docker compose stop plex`

Within ~30s, expect a Telegram message: `🔴 Plex is down!` and a monitor log line `Health: Plex is DOWN`.

Then run: `docker compose start plex`

Within ~2 minutes (next health-check tick), expect: `✅ Plex is back online` and `Health: Plex recovered`.

- [ ] **Step 10: Verify the comment-out is reversible**

This step is documentation, not destructive. Open `docker-compose.yml`:
- Confirm the `# ── DISABLED: replaced by Plex ──` block is present and contains the full Jellyfin service definition (every line prefixed with `# `).
- Confirm reverting would just be: uncomment the Jellyfin block, comment out the `plex` service block, change the `monitor` service env from `PLEX_URL`/`PLEX_TOKEN` back to `JELLYFIN_URL`. (Note: `monitor.py` itself was rewritten — reverting the Python would require `git revert` of Task 3's commit. This is intentional per the design doc.)

- [ ] **Step 11: If everything passed, mark the implementation done**

If any step above failed, file the failure as a follow-up task and decide whether to revert or fix forward. If all steps passed, the migration is complete — Plex is the active media server and the stack auto-updates Plex via Watchtower like the rest of the services.

---

## Self-Review Notes (for the implementer)

The plan covers every section of the spec:

| Spec section | Plan task |
|---|---|
| docker-compose.yml — Plex service | Task 2, Step 2 |
| docker-compose.yml — Jellyfin commented out | Task 2, Step 3 |
| docker-compose.yml — monitor env vars | Task 2, Step 4 |
| docker-compose.yml — header comment | Task 2, Step 1 |
| setup.sh — PLEX_CLAIM prompt | Task 5, Step 1 |
| setup.sh — wait_for_service Plex | Task 5, Step 2 |
| setup.sh — token extraction from Preferences.xml | Task 5, Step 3 |
| setup.sh — add_plex_connection | Task 5, Step 3 |
| setup.sh — Telegram description / banner URLs | Task 5, Steps 4–7 |
| monitor.py — env vars | Task 3, Steps 1, 7 |
| monitor.py — plex_scan() | Task 3, Step 2 |
| monitor.py — call site renames | Task 3, Step 3 |
| monitor.py — notification text | Task 3, Steps 4–6 |
| monitor.py — health check | Task 3, Step 8 |
| ~~bot.py — notification text~~ | ~~Task 4~~ — removed during execution; bot.py is gitignored and not part of the deployed monitor service |
| README — all targeted swaps | Task 6 |
| Manual smoke test | Task 7 |

`.env.example` updates (Task 1) aren't explicitly in the spec but are required for the `PLEX_CLAIM`/`PLEX_TOKEN` env vars referenced by `docker-compose.yml` to work — surfaced during implementation planning.
