#!/bin/bash
# =============================================================================
# Media Stack Auto-Setup Script
# Configures all services after first docker compose up
#
# Prerequisites:
#   - docker compose up -d has been run
#   - All containers are healthy/running
#   - .env is filled with your values
#
# Usage: ./setup.sh
# =============================================================================

set -euo pipefail

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

log()  { echo -e "${GREEN}[✓]${NC} $1"; }
warn() { echo -e "${YELLOW}[!]${NC} $1"; }
err()  { echo -e "${RED}[✗]${NC} $1"; }
info() { echo -e "${CYAN}[→]${NC} $1"; }

# Load .env (handles values with spaces and special characters)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -f "$SCRIPT_DIR/.env" ]; then
    while IFS= read -r line; do
        # Skip comments and empty lines
        [[ -z "$line" || "$line" =~ ^[[:space:]]*# ]] && continue
        # Extract key and value
        key="${line%%=*}"
        val="${line#*=}"
        # Strip inline comments: only strip "  # comment" (space+space+hash)
        # This preserves hash characters in values like API keys and bot tokens
        val=$(echo "$val" | sed 's/  #.*$//')
        # Trim trailing whitespace
        val=$(echo "$val" | sed 's/[[:space:]]*$//')
        export "$key=$val"
    done < "$SCRIPT_DIR/.env"
else
    err ".env file not found in $SCRIPT_DIR"
    exit 1
fi

# Defaults — all services use MEDIA_USER/MEDIA_PASS
MEDIA_USER="${MEDIA_USER:-admin}"
MEDIA_PASS="${MEDIA_PASS:-mediastack2026}"
TELEGRAM_CHAT_ID="${TELEGRAM_CHAT_ID:-}"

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
            sed -i.bak "s|^PLEX_CLAIM=.*|PLEX_CLAIM=$PLEX_CLAIM|" "$SCRIPT_DIR/.env" && rm -f "$SCRIPT_DIR/.env.bak"
        else
            echo "PLEX_CLAIM=$PLEX_CLAIM" >> "$SCRIPT_DIR/.env"
        fi
        export PLEX_CLAIM
        log "PLEX_CLAIM saved to .env — recreating Plex to consume the claim..."
        docker compose up -d --force-recreate plex >/dev/null 2>&1 || true
    fi
fi

echo ""
echo "============================================"
echo "  Media Stack Auto-Setup"
echo "============================================"
echo ""

# ─────────────────────────────────────────────
# Wait for services
# ─────────────────────────────────────────────
wait_for_service() {
    local name="$1" url="$2" max_attempts="${3:-30}"
    info "Waiting for $name..."
    for i in $(seq 1 "$max_attempts"); do
        if curl -sf -o /dev/null "$url" 2>/dev/null; then
            log "$name is ready"
            return 0
        fi
        sleep 2
    done
    err "$name did not start within $((max_attempts * 2))s"
    return 1
}

wait_for_service "Gluetun"     "http://localhost:8080" 45
wait_for_service "Radarr"      "http://localhost:7878" 30
wait_for_service "Sonarr"      "http://localhost:8989" 30
wait_for_service "Prowlarr"    "http://localhost:9696" 30
wait_for_service "Plex"        "http://localhost:32400/identity" 60

# ─────────────────────────────────────────────
# 1. qBittorrent
# ─────────────────────────────────────────────
echo ""
info "Configuring qBittorrent..."

# Get temp password from logs
QB_TEMP_PASS=$(docker compose logs qbittorrent 2>&1 | grep -o "temporary password.*" | tail -1 | awk '{print $NF}' || true)
if [ -z "$QB_TEMP_PASS" ]; then
    warn "Could not find qBittorrent temp password, trying default"
    QB_TEMP_PASS="adminadmin"
fi

# Login
QB_COOKIE=$(curl -s -c - http://localhost:8080/api/v2/auth/login \
    -d "username=admin&password=$QB_TEMP_PASS" 2>/dev/null | grep SID | awk '{print $NF}' || true)

if [ -z "$QB_COOKIE" ]; then
    # Try with the permanent password (already configured)
    QB_COOKIE=$(curl -s -c - http://localhost:8080/api/v2/auth/login \
        -d "username=admin&password=$MEDIA_PASS" 2>/dev/null | grep SID | awk '{print $NF}' || true)
fi

if [ -n "$QB_COOKIE" ]; then
    # Set permanent password, download path, and disable seeding (ratio=0).
    # current_network_interface=tun0: bind libtorrent to gluetun's VPN
    # interface so it re-binds when gluetun bounces the tunnel (otherwise
    # qbit is left with dead sockets: "firewalled", 0 DHT nodes, all
    # torrents silently stalled). Also acts as a second kill-switch.
    # bypass_local_auth: lets the container healthcheck query the API
    # without credentials (requests from inside gluetun's netns).
    # bypass_auth_subnet_whitelist: no WebUI login at all from loopback,
    # the LAN, the docker bridges, or the tailnet (100.64.0.0/10). The
    # stack is never exposed to the internet — remote access is Tailscale
    # only — so the login prompt bought nothing. A password is still set
    # so anything arriving from outside those subnets is refused.
    curl -s -b "SID=$QB_COOKIE" http://localhost:8080/api/v2/app/setPreferences \
        -d "json={\"web_ui_password\":\"$MEDIA_PASS\",\"save_path\":\"/movies\",\"dht\":true,\"pex\":true,\"lsd\":true,\"max_ratio_enabled\":true,\"max_ratio\":0,\"max_ratio_act\":0,\"auto_tmm_enabled\":true,\"dont_count_slow_torrents\":true,\"current_network_interface\":\"tun0\",\"bypass_local_auth\":true,\"bypass_auth_subnet_whitelist_enabled\":true,\"bypass_auth_subnet_whitelist\":\"127.0.0.0/8,192.168.0.0/16,172.16.0.0/12,10.0.0.0/8,100.64.0.0/10\"}" >/dev/null

    # Create categories — downloads go directly to media folders
    curl -s -b "SID=$QB_COOKIE" http://localhost:8080/api/v2/torrents/createCategory \
        -d "category=radarr&savePath=/downloads" >/dev/null 2>&1 || true
    curl -s -b "SID=$QB_COOKIE" http://localhost:8080/api/v2/torrents/createCategory \
        -d "category=sonarr&savePath=/downloads" >/dev/null 2>&1 || true

    log "qBittorrent configured (no WebUI login from LAN/Tailscale, no seeding)"
else
    err "Could not log into qBittorrent"
fi

# ─────────────────────────────────────────────
# 2. Get API keys
# ─────────────────────────────────────────────
RADARR_KEY=$(docker exec radarr cat /config/config.xml 2>/dev/null | sed -n 's:.*<ApiKey>\(.*\)</ApiKey>.*:\1:p')
SONARR_KEY=$(docker exec sonarr cat /config/config.xml 2>/dev/null | sed -n 's:.*<ApiKey>\(.*\)</ApiKey>.*:\1:p')
PROWLARR_KEY=$(docker exec prowlarr cat /config/config.xml 2>/dev/null | sed -n 's:.*<ApiKey>\(.*\)</ApiKey>.*:\1:p')

if [ -z "$RADARR_KEY" ]; then err "Could not get Radarr API key"; exit 1; fi
if [ -z "$SONARR_KEY" ]; then err "Could not get Sonarr API key"; exit 1; fi
if [ -z "$PROWLARR_KEY" ]; then err "Could not get Prowlarr API key"; exit 1; fi

log "Radarr API key:  $RADARR_KEY"
log "Sonarr API key:  $SONARR_KEY"
log "Prowlarr API key: $PROWLARR_KEY"

# Verify APIs are actually responding
for SVC_NAME in "Radarr:7878:$RADARR_KEY" "Sonarr:8989:$SONARR_KEY"; do
    SVC=$(echo "$SVC_NAME" | cut -d: -f1)
    PORT=$(echo "$SVC_NAME" | cut -d: -f2)
    KEY=$(echo "$SVC_NAME" | cut -d: -f3-)
    info "Waiting for $SVC API..."
    for _try in $(seq 1 20); do
        API_OK=$(curl -sf "http://localhost:$PORT/api/v3/system/status" -H "X-Api-Key: $KEY" -o /dev/null -w "%{http_code}" 2>/dev/null || true)
        [ "$API_OK" = "200" ] && break
        sleep 3
    done
    [ "$API_OK" = "200" ] && log "$SVC API ready" || err "$SVC API not responding"
done

# Update .env with current API keys (always sync to running instance)
for KV in "RADARR_API_KEY=$RADARR_KEY" "SONARR_API_KEY=$SONARR_KEY"; do
    KEY_NAME="${KV%%=*}"
    KEY_VAL="${KV#*=}"
    if grep -q "^$KEY_NAME=" "$SCRIPT_DIR/.env" 2>/dev/null; then
        sed -i.bak "s/^$KEY_NAME=.*/$KEY_NAME=$KEY_VAL/" "$SCRIPT_DIR/.env"
        rm -f "$SCRIPT_DIR/.env.bak"
    else
        echo "$KEY_NAME=$KEY_VAL" >> "$SCRIPT_DIR/.env"
    fi
done
log "Updated .env with API keys"

# Bot API token for the authenticated HTTP/MCP interface (Grok / LLM assistants)
if [ -z "${BOT_API_TOKEN:-}" ]; then
    BOT_API_TOKEN=$(openssl rand -hex 32 2>/dev/null || python3 -c "import secrets; print(secrets.token_hex(32))")
    if grep -q "^BOT_API_TOKEN=" "$SCRIPT_DIR/.env" 2>/dev/null; then
        sed -i.bak "s/^BOT_API_TOKEN=.*/BOT_API_TOKEN=$BOT_API_TOKEN/" "$SCRIPT_DIR/.env"
        rm -f "$SCRIPT_DIR/.env.bak"
    else
        echo "BOT_API_TOKEN=$BOT_API_TOKEN" >> "$SCRIPT_DIR/.env"
    fi
    export BOT_API_TOKEN
    log "Generated BOT_API_TOKEN and saved to .env (bot API on port 8787)"
else
    log "BOT_API_TOKEN already set"
fi

# Detect and save local IP for service URLs in notifications
DETECTED_IP=$(ip route get 1.1.1.1 2>/dev/null | grep -oP 'src \K[\d.]+' || hostname -I 2>/dev/null | awk '{print $1}' || echo "localhost")
if grep -q "^LOCAL_IP=" "$SCRIPT_DIR/.env" 2>/dev/null; then
    sed -i.bak "s/^LOCAL_IP=.*/LOCAL_IP=$DETECTED_IP/" "$SCRIPT_DIR/.env"
    rm -f "$SCRIPT_DIR/.env.bak"
else
    echo "LOCAL_IP=$DETECTED_IP" >> "$SCRIPT_DIR/.env"
fi
log "Local IP: $DETECTED_IP"

# ─────────────────────────────────────────────
# 3. Radarr — Root folder + Download Client
# ─────────────────────────────────────────────
echo ""
info "Configuring Radarr..."

# Ensure root folder exists
EXISTING_RF=$(curl -s http://localhost:7878/api/v3/rootfolder \
    -H "X-Api-Key: $RADARR_KEY" | python3 -c "import sys,json; print(len(json.load(sys.stdin)))" 2>/dev/null)

if [ "$EXISTING_RF" = "0" ]; then
    curl -s -X POST http://localhost:7878/api/v3/rootfolder \
        -H "X-Api-Key: $RADARR_KEY" \
        -H "Content-Type: application/json" \
        -d '{"path": "/movies"}' >/dev/null
    log "Radarr → root folder /movies added"
else
    log "Radarr → root folder already configured (skipped)"
fi

# Check if download client already exists
EXISTING_DC=$(curl -s http://localhost:7878/api/v3/downloadclient \
    -H "X-Api-Key: $RADARR_KEY" | python3 -c "import sys,json; print(len(json.load(sys.stdin)))" 2>/dev/null)

if [ "$EXISTING_DC" = "0" ]; then
    curl -s -X POST http://localhost:7878/api/v3/downloadclient \
        -H "X-Api-Key: $RADARR_KEY" \
        -H "Content-Type: application/json" \
        -d "{
            \"enable\": true,
            \"protocol\": \"torrent\",
            \"priority\": 1,
            \"removeCompletedDownloads\": true,
            \"removeFailedDownloads\": true,
            \"name\": \"qBittorrent\",
            \"implementation\": \"QBittorrent\",
            \"configContract\": \"QBittorrentSettings\",
            \"fields\": [
                {\"name\": \"host\", \"value\": \"gluetun\"},
                {\"name\": \"port\", \"value\": 8080},
                {\"name\": \"useSsl\", \"value\": false},
                {\"name\": \"urlBase\"},
                {\"name\": \"username\", \"value\": \"admin\"},
                {\"name\": \"password\", \"value\": \"$MEDIA_PASS\"},
                {\"name\": \"movieCategory\", \"value\": \"radarr\"},
                {\"name\": \"movieImportedCategory\"},
                {\"name\": \"recentMoviePriority\", \"value\": 0},
                {\"name\": \"olderMoviePriority\", \"value\": 0},
                {\"name\": \"initialState\", \"value\": 0},
                {\"name\": \"sequentialOrder\", \"value\": true},
                {\"name\": \"firstAndLast\", \"value\": true}
            ]
        }" >/dev/null
    log "Radarr → qBittorrent download client added"
else
    log "Radarr → download client already configured (skipped)"
fi

# ─────────────────────────────────────────────
# 4. Radarr — Enable movie renaming
# ─────────────────────────────────────────────
curl -s http://localhost:7878/api/v3/config/naming \
    -H "X-Api-Key: $RADARR_KEY" | python3 -c "
import sys,json
d = json.load(sys.stdin)
d['renameMovies'] = True
print(json.dumps(d))
" | curl -s -X PUT http://localhost:7878/api/v3/config/naming \
    -H "X-Api-Key: $RADARR_KEY" -H "Content-Type: application/json" -d @- >/dev/null
log "Radarr → movie renaming enabled"

# Disable hardlinks (avoids duplicate files since download + movie folder are the same)
# Enable delete empty folders after import
curl -s http://localhost:7878/api/v3/config/mediamanagement \
    -H "X-Api-Key: $RADARR_KEY" | python3 -c "
import sys,json
d = json.load(sys.stdin)
d['copyUsingHardlinks'] = False
d['deleteEmptyFolders'] = True
print(json.dumps(d))
" | curl -s -X PUT http://localhost:7878/api/v3/config/mediamanagement \
    -H "X-Api-Key: $RADARR_KEY" -H "Content-Type: application/json" -d @- >/dev/null
log "Radarr → hardlinks disabled, empty folder cleanup enabled"

# ─────────────────────────────────────────────
# 4b. Radarr — Custom format: prefer 5.1/Atmos/DTS-HD audio
# ─────────────────────────────────────────────
EXISTING_CF=$(curl -s http://localhost:7878/api/v3/customformat \
    -H "X-Api-Key: $RADARR_KEY" | python3 -c "import sys,json; print(len(json.load(sys.stdin)))" 2>/dev/null)

if [ "$EXISTING_CF" = "0" ]; then
    CF_ID=$(curl -s -X POST "http://localhost:7878/api/v3/customformat" \
        -H "X-Api-Key: $RADARR_KEY" \
        -H "Content-Type: application/json" \
        -d '{
            "name": "Good Audio (5.1/Atmos/DTS-HD)",
            "includeCustomFormatWhenRenaming": false,
            "specifications": [
                {"name":"Dolby Atmos","implementation":"ReleaseTitleSpecification","negate":false,"required":false,"fields":[{"name":"value","value":"\\batmos\\b"}]},
                {"name":"DTS-HD MA","implementation":"ReleaseTitleSpecification","negate":false,"required":false,"fields":[{"name":"value","value":"\\bdts[-. ]?hd([-. ]?ma)?\\b"}]},
                {"name":"TrueHD","implementation":"ReleaseTitleSpecification","negate":false,"required":false,"fields":[{"name":"value","value":"\\btruehd\\b"}]},
                {"name":"5.1 Surround","implementation":"ReleaseTitleSpecification","negate":false,"required":false,"fields":[{"name":"value","value":"\\b5[. ]1\\b"}]},
                {"name":"7.1 Surround","implementation":"ReleaseTitleSpecification","negate":false,"required":false,"fields":[{"name":"value","value":"\\b7[. ]1\\b"}]}
            ]
        }' | python3 -c "import sys,json; print(json.load(sys.stdin)['id'])" 2>/dev/null)
    log "Radarr → custom format 'Good Audio' created (ID $CF_ID)"
else
    CF_ID=$(curl -s http://localhost:7878/api/v3/customformat \
        -H "X-Api-Key: $RADARR_KEY" | python3 -c "import sys,json; print(json.load(sys.stdin)[0]['id'])" 2>/dev/null)
    log "Radarr → custom format already exists (skipped)"
fi

# ─────────────────────────────────────────────
# 4c. Radarr — Configure HD-1080p profile (upgrade enabled, prefer good audio)
# ─────────────────────────────────────────────
PROFILE_JSON=$(curl -s "http://localhost:7878/api/v3/qualityprofile/4" -H "X-Api-Key: $RADARR_KEY")
NEEDS_UPDATE=$(echo "$PROFILE_JSON" | python3 -c "
import sys,json
p = json.load(sys.stdin)
# Check if already configured
if not p['upgradeAllowed']:
    print('no')
else:
    print('yes')
" 2>/dev/null)

if [ "$NEEDS_UPDATE" = "yes" ]; then
    echo "$PROFILE_JSON" | python3 -c "
import sys,json
p = json.load(sys.stdin)
p['upgradeAllowed'] = False
# Disable HDTV-1080p (poor audio usually)
for item in p['items']:
    q = item.get('quality', {})
    if q.get('id') == 9:
        item['allowed'] = False
# Add good audio custom format with score boost
p['formatItems'] = [{'format': $CF_ID, 'name': 'Good Audio (5.1/Atmos/DTS-HD)', 'score': 100}]
p['minFormatScore'] = 0
p['cutoffFormatScore'] = 0
print(json.dumps(p))
" | curl -s -X PUT "http://localhost:7878/api/v3/qualityprofile/4" \
        -H "X-Api-Key: $RADARR_KEY" \
        -H "Content-Type: application/json" \
        -d @- >/dev/null
    log "Radarr → HD-1080p profile: upgrades disabled, prefer 5.1/Atmos"
else
    log "Radarr → HD-1080p profile already configured (skipped)"
fi

# ─────────────────────────────────────────────
# 4d. Radarr — Set quality size limits (MB per minute of runtime)
#   WEBDL/WEBRip-1080p: max ~6 GB for a 2hr movie
#   Bluray-1080p: max ~12 GB
#   Remux-1080p: max ~18 GB
# ─────────────────────────────────────────────
update_quality_size() {
    local qd_id="$1" min_size="$2" pref_size="$3" max_size="$4"
    CURRENT=$(curl -s "http://localhost:7878/api/v3/qualitydefinition/$qd_id" -H "X-Api-Key: $RADARR_KEY")
    NEEDS_UPDATE=$(echo "$CURRENT" | python3 -c "
import sys,json
d=json.load(sys.stdin)
print('yes' if d.get('maxSize') is None or d.get('maxSize',0) != $max_size else 'no')
" 2>/dev/null)
    if [ "$NEEDS_UPDATE" = "yes" ]; then
        echo "$CURRENT" | python3 -c "
import sys,json
d=json.load(sys.stdin)
d['minSize']=$min_size; d['preferredSize']=$pref_size; d['maxSize']=$max_size
print(json.dumps(d))
" | curl -s -X PUT "http://localhost:7878/api/v3/qualitydefinition/$qd_id" \
            -H "X-Api-Key: $RADARR_KEY" -H "Content-Type: application/json" -d @- >/dev/null
        return 0
    fi
    return 1
}

SIZES_UPDATED=0
update_quality_size 20 2 15 50 && SIZES_UPDATED=1   # WEBDL-1080p
update_quality_size 21 2 15 50 && SIZES_UPDATED=1   # WEBRip-1080p
update_quality_size 22 5 50 100 && SIZES_UPDATED=1  # Bluray-1080p
update_quality_size 23 5 80 150 && SIZES_UPDATED=1  # Remux-1080p

if [ "$SIZES_UPDATED" = "1" ]; then
    log "Radarr → quality size limits set (WEBDL max ~6GB, Bluray max ~12GB, Remux max ~18GB)"
else
    log "Radarr → quality size limits already configured (skipped)"
fi

# ─────────────────────────────────────────────
# 4d. Radarr — Set login credentials
# ─────────────────────────────────────────────
RADARR_AUTH=$(curl -s "http://localhost:7878/api/v3/config/host" -H "X-Api-Key: $RADARR_KEY" | python3 -c "import sys,json; print(json.load(sys.stdin)['authenticationMethod'])" 2>/dev/null)
if [ "$RADARR_AUTH" != "external" ]; then
    curl -s "http://localhost:7878/api/v3/config/host" -H "X-Api-Key: $RADARR_KEY" | python3 -c "
import sys,json
d = json.load(sys.stdin)
# 'external' = no login at all. Safe here: nothing is port-forwarded and
# remote access is Tailscale-only. 'disabledForLocalAddresses' would still
# prompt over Tailscale, whose 100.64.0.0/10 addresses aren't "local".
d['authenticationMethod'] = 'external'
d['authenticationRequired'] = 'disabledForLocalAddresses'
print(json.dumps(d))
" | curl -s -X PUT "http://localhost:7878/api/v3/config/host" \
        -H "X-Api-Key: $RADARR_KEY" \
        -H "Content-Type: application/json" \
        -d @- >/dev/null
    log "Radarr → authentication disabled (Tailscale-only access)"
else
    log "Radarr → authentication already disabled (skipped)"
fi

# ─────────────────────────────────────────────
# 5. Radarr — Set RSS sync interval (6 hours)
# ─────────────────────────────────────────────
curl -s -X PUT http://localhost:7878/api/v3/config/indexer \
    -H "X-Api-Key: $RADARR_KEY" \
    -H "Content-Type: application/json" \
    -d '{"rssSyncInterval": 360, "id": 1}' >/dev/null
log "Radarr → RSS sync interval set to 360 min (6 hours)"

# ─────────────────────────────────────────────
# 6. Radarr — Telegram notifications
# ─────────────────────────────────────────────
if [ -n "$TELEGRAM_BOT_TOKEN" ] && [ -n "$TELEGRAM_CHAT_ID" ]; then
    EXISTING_NOTIF=$(curl -s http://localhost:7878/api/v3/notification \
        -H "X-Api-Key: $RADARR_KEY" | python3 -c "
import sys,json
notifs = json.load(sys.stdin)
print(len([n for n in notifs if n['implementation'] == 'Telegram']))
" 2>/dev/null)

    if [ "$EXISTING_NOTIF" = "0" ]; then
        curl -s -X POST http://localhost:7878/api/v3/notification \
            -H "X-Api-Key: $RADARR_KEY" \
            -H "Content-Type: application/json" \
            -d "{
                \"name\": \"Telegram\",
                \"implementation\": \"Telegram\",
                \"configContract\": \"TelegramSettings\",
                \"onGrab\": true,
                \"onDownload\": true,
                \"onUpgrade\": true,
                \"onMovieAdded\": true,
                \"onMovieDelete\": false,
                \"onMovieFileDelete\": false,
                \"onHealthIssue\": true,
                \"fields\": [
                    {\"name\": \"botToken\", \"value\": \"$TELEGRAM_BOT_TOKEN\"},
                    {\"name\": \"chatId\", \"value\": \"$TELEGRAM_CHAT_ID\"},
                    {\"name\": \"topicId\"},
                    {\"name\": \"sendSilently\", \"value\": false},
                    {\"name\": \"includeAppNameInTitle\", \"value\": true},
                    {\"name\": \"includeInstanceNameInTitle\", \"value\": false},
                    {\"name\": \"metadataLinks\", \"value\": []}
                ]
            }" >/dev/null
        log "Radarr → Telegram notifications enabled"
    else
        log "Radarr → Telegram notification already exists (skipped)"
    fi
else
    warn "Radarr → Telegram not configured (set TELEGRAM_CHAT_ID in .env)"
    warn "  Get your chat ID: message @userinfobot on Telegram"
fi

# =============================================================================
# SONARR CONFIGURATION
# =============================================================================
echo ""
info "Configuring Sonarr..."

# Root folder
EXISTING_RF_S=$(curl -s http://localhost:8989/api/v3/rootfolder \
    -H "X-Api-Key: $SONARR_KEY" | python3 -c "import sys,json; print(len(json.load(sys.stdin)))" 2>/dev/null)
if [ "$EXISTING_RF_S" = "0" ]; then
    curl -s -X POST http://localhost:8989/api/v3/rootfolder \
        -H "X-Api-Key: $SONARR_KEY" \
        -H "Content-Type: application/json" \
        -d '{"path": "/tv"}' >/dev/null
    log "Sonarr → root folder /tv added"
else
    log "Sonarr → root folder already configured (skipped)"
fi

# Download client (qBittorrent)
EXISTING_DC_S=$(curl -s http://localhost:8989/api/v3/downloadclient \
    -H "X-Api-Key: $SONARR_KEY" | python3 -c "import sys,json; print(len(json.load(sys.stdin)))" 2>/dev/null)
if [ "$EXISTING_DC_S" = "0" ]; then
    curl -s -X POST http://localhost:8989/api/v3/downloadclient \
        -H "X-Api-Key: $SONARR_KEY" \
        -H "Content-Type: application/json" \
        -d "{
            \"enable\": true,
            \"protocol\": \"torrent\",
            \"priority\": 1,
            \"removeCompletedDownloads\": true,
            \"removeFailedDownloads\": true,
            \"name\": \"qBittorrent\",
            \"implementation\": \"QBittorrent\",
            \"configContract\": \"QBittorrentSettings\",
            \"fields\": [
                {\"name\": \"host\", \"value\": \"gluetun\"},
                {\"name\": \"port\", \"value\": 8080},
                {\"name\": \"useSsl\", \"value\": false},
                {\"name\": \"urlBase\"},
                {\"name\": \"username\", \"value\": \"admin\"},
                {\"name\": \"password\", \"value\": \"$MEDIA_PASS\"},
                {\"name\": \"tvCategory\", \"value\": \"sonarr\"},
                {\"name\": \"tvImportedCategory\"},
                {\"name\": \"recentTvPriority\", \"value\": 0},
                {\"name\": \"olderTvPriority\", \"value\": 0},
                {\"name\": \"initialState\", \"value\": 0},
                {\"name\": \"sequentialOrder\", \"value\": true},
                {\"name\": \"firstAndLast\", \"value\": true},
                {\"name\": \"contentLayout\", \"value\": 0}
            ]
        }" >/dev/null
    log "Sonarr → qBittorrent download client added"
else
    log "Sonarr → download client already configured (skipped)"
fi

# Disable renaming (same as Radarr — avoid interrupting streams)
curl -s http://localhost:8989/api/v3/config/naming \
    -H "X-Api-Key: $SONARR_KEY" | python3 -c "
import sys,json
d = json.load(sys.stdin)
d['renameEpisodes'] = True
print(json.dumps(d))
" | curl -s -X PUT http://localhost:8989/api/v3/config/naming \
    -H "X-Api-Key: $SONARR_KEY" -H "Content-Type: application/json" -d @- >/dev/null
log "Sonarr → episode renaming enabled"

# Disable hardlinks
curl -s http://localhost:8989/api/v3/config/mediamanagement \
    -H "X-Api-Key: $SONARR_KEY" | python3 -c "
import sys,json
d = json.load(sys.stdin)
d['copyUsingHardlinks'] = False
d['deleteEmptyFolders'] = True
print(json.dumps(d))
" | curl -s -X PUT http://localhost:8989/api/v3/config/mediamanagement \
    -H "X-Api-Key: $SONARR_KEY" -H "Content-Type: application/json" -d @- >/dev/null
log "Sonarr → hardlinks disabled"

# RSS sync interval
curl -s -X PUT http://localhost:8989/api/v3/config/indexer \
    -H "X-Api-Key: $SONARR_KEY" \
    -H "Content-Type: application/json" \
    -d '{"rssSyncInterval": 360, "id": 1}' >/dev/null
log "Sonarr → RSS sync interval set to 360 min"

# Login credentials
SONARR_AUTH=$(curl -s "http://localhost:8989/api/v3/config/host" -H "X-Api-Key: $SONARR_KEY" | python3 -c "import sys,json; print(json.load(sys.stdin)['authenticationMethod'])" 2>/dev/null)
if [ "$SONARR_AUTH" != "external" ]; then
    curl -s "http://localhost:8989/api/v3/config/host" -H "X-Api-Key: $SONARR_KEY" | python3 -c "
import sys,json
d = json.load(sys.stdin)
# 'external' = no login at all. Safe here: nothing is port-forwarded and
# remote access is Tailscale-only. 'disabledForLocalAddresses' would still
# prompt over Tailscale, whose 100.64.0.0/10 addresses aren't "local".
d['authenticationMethod'] = 'external'
d['authenticationRequired'] = 'disabledForLocalAddresses'
print(json.dumps(d))
" | curl -s -X PUT "http://localhost:8989/api/v3/config/host" \
        -H "X-Api-Key: $SONARR_KEY" -H "Content-Type: application/json" -d @- >/dev/null
    log "Sonarr → authentication disabled (Tailscale-only access)"
else
    log "Sonarr → authentication already disabled (skipped)"
fi

# Telegram notifications
if [ -n "$TELEGRAM_BOT_TOKEN" ] && [ -n "$TELEGRAM_CHAT_ID" ]; then
    EXISTING_NOTIF_S=$(curl -s http://localhost:8989/api/v3/notification \
        -H "X-Api-Key: $SONARR_KEY" | python3 -c "
import sys,json
print(len([n for n in json.load(sys.stdin) if n['implementation'] == 'Telegram']))
" 2>/dev/null)
    if [ "$EXISTING_NOTIF_S" = "0" ]; then
        curl -s -X POST http://localhost:8989/api/v3/notification \
            -H "X-Api-Key: $SONARR_KEY" \
            -H "Content-Type: application/json" \
            -d "{
                \"name\": \"Telegram\",
                \"implementation\": \"Telegram\",
                \"configContract\": \"TelegramSettings\",
                \"onGrab\": true,
                \"onDownload\": true,
                \"onUpgrade\": true,
                \"onHealthIssue\": true,
                \"fields\": [
                    {\"name\": \"botToken\", \"value\": \"$TELEGRAM_BOT_TOKEN\"},
                    {\"name\": \"chatId\", \"value\": \"$TELEGRAM_CHAT_ID\"},
                    {\"name\": \"topicId\"},
                    {\"name\": \"sendSilently\", \"value\": false},
                    {\"name\": \"includeAppNameInTitle\", \"value\": true},
                    {\"name\": \"includeInstanceNameInTitle\", \"value\": false},
                    {\"name\": \"metadataLinks\", \"value\": []}
                ]
            }" >/dev/null
        log "Sonarr → Telegram notifications enabled"
    else
        log "Sonarr → Telegram notification already exists (skipped)"
    fi
fi

# ─────────────────────────────────────────────
# 7. Prowlarr — Connect to Radarr + Sonarr
# ─────────────────────────────────────────────
echo ""
info "Configuring Prowlarr..."

CONNECTED_APPS=$(curl -s http://localhost:9696/api/v1/applications \
    -H "X-Api-Key: $PROWLARR_KEY" | python3 -c "import sys,json; print(' '.join(a['name'] for a in json.load(sys.stdin)))" 2>/dev/null || true)

add_prowlarr_app() {
    local name="$1" impl="$2" contract="$3" url="$4" key="$5" cats="$6"
    if echo "$CONNECTED_APPS" | grep -q "$name"; then
        log "Prowlarr → $name already connected (skipped)"
        return
    fi
    curl -s -X POST http://localhost:9696/api/v1/applications \
        -H "X-Api-Key: $PROWLARR_KEY" \
        -H "Content-Type: application/json" \
        -d "{
            \"name\": \"$name\",
            \"syncLevel\": \"fullSync\",
            \"implementation\": \"$impl\",
            \"configContract\": \"${contract}Settings\",
            \"fields\": [
                {\"name\": \"prowlarrUrl\", \"value\": \"http://prowlarr:9696\"},
                {\"name\": \"baseUrl\", \"value\": \"$url\"},
                {\"name\": \"apiKey\", \"value\": \"$key\"},
                {\"name\": \"syncCategories\", \"value\": $cats},
                {\"name\": \"syncRejectBlocklistedTorrentHashesWhileGrabbing\", \"value\": false}
            ]
        }" >/dev/null
    log "Prowlarr → $name connected (indexers will auto-sync)"
}

add_prowlarr_app "Radarr" "Radarr" "Radarr" "http://radarr:7878" "$RADARR_KEY" "[2000,2010,2020,2030,2040,2045,2050,2060,2070,2080,2090]"
add_prowlarr_app "Sonarr" "Sonarr" "Sonarr" "http://sonarr:8989" "$SONARR_KEY" "[5000,5010,5020,5030,5040,5045,5050,5060,5070,5080,5090]"

# ─────────────────────────────────────────────
# 7a. Prowlarr — Set login credentials
# ─────────────────────────────────────────────
PROWLARR_AUTH=$(curl -s "http://localhost:9696/api/v1/config/host" -H "X-Api-Key: $PROWLARR_KEY" | python3 -c "import sys,json; print(json.load(sys.stdin)['authenticationMethod'])" 2>/dev/null)
if [ "$PROWLARR_AUTH" != "external" ]; then
    curl -s "http://localhost:9696/api/v1/config/host" -H "X-Api-Key: $PROWLARR_KEY" | python3 -c "
import sys,json
d = json.load(sys.stdin)
# 'external' = no login at all. Safe here: nothing is port-forwarded and
# remote access is Tailscale-only. 'disabledForLocalAddresses' would still
# prompt over Tailscale, whose 100.64.0.0/10 addresses aren't "local".
d['authenticationMethod'] = 'external'
d['authenticationRequired'] = 'disabledForLocalAddresses'
print(json.dumps(d))
" | curl -s -X PUT "http://localhost:9696/api/v1/config/host" \
        -H "X-Api-Key: $PROWLARR_KEY" \
        -H "Content-Type: application/json" \
        -d @- >/dev/null
    log "Prowlarr → authentication disabled (Tailscale-only access)"
else
    log "Prowlarr → authentication already disabled (skipped)"
fi

# ─────────────────────────────────────────────
# 7b. Prowlarr — Add public torrent indexers
# ─────────────────────────────────────────────
EXISTING_INDEXERS=$(curl -s http://localhost:9696/api/v1/indexer \
    -H "X-Api-Key: $PROWLARR_KEY" | python3 -c "import sys,json; print(len(json.load(sys.stdin)))" 2>/dev/null)

if [ "$EXISTING_INDEXERS" = "0" ]; then
    info "Adding public torrent indexers..."

    add_prowlarr_indexer() {
        local name="$1" defFile="$2" baseUrl="$3" impl="${4:-Cardigann}" contract="${5:-CardigannSettings}" extra="${6:-}"

        local def_field=""
        [ "$impl" = "Cardigann" ] && def_field="{\"name\": \"definitionFile\", \"value\": \"$defFile\"},"

        local resp
        resp=$(curl -s -X POST "http://localhost:9696/api/v1/indexer" \
            -H "X-Api-Key: $PROWLARR_KEY" \
            -H "Content-Type: application/json" \
            -d "{
                \"name\": \"$name\",
                \"implementation\": \"$impl\",
                \"configContract\": \"$contract\",
                \"protocol\": \"torrent\",
                \"privacy\": \"public\",
                \"enable\": true,
                \"priority\": 25,
                \"appProfileId\": 1,
                \"fields\": [
                    $def_field
                    {\"name\": \"baseUrl\", \"value\": \"$baseUrl\"},
                    {\"name\": \"baseSettings.queryLimit\"},
                    {\"name\": \"baseSettings.grabLimit\"},
                    {\"name\": \"baseSettings.limitsUnit\", \"value\": 0},
                    {\"name\": \"torrentBaseSettings.appMinimumSeeders\", \"value\": 1},
                    {\"name\": \"torrentBaseSettings.seedRatio\"},
                    {\"name\": \"torrentBaseSettings.seedTime\"},
                    {\"name\": \"torrentBaseSettings.packSeedTime\"},
                    {\"name\": \"torrentBaseSettings.preferMagnetUrl\", \"value\": true}
                    $extra
                ]
            }" 2>&1)

        local id
        id=$(echo "$resp" | python3 -c "import sys,json; print(json.load(sys.stdin).get('id',''))" 2>/dev/null || true)
        if [ -n "$id" ]; then
            log "  $name added"
        else
            warn "  $name failed (may need Cloudflare bypass — add manually)"
        fi
    }

    # Knaben — meta-search aggregator, very reliable
    add_prowlarr_indexer "Knaben" "" "" "Knaben" "NoAuthTorrentBaseSettings"

    # YTS — small movie files, great for limited storage
    add_prowlarr_indexer "YTS" "yts" "https://yts.bz/"

    # The Pirate Bay
    add_prowlarr_indexer "The Pirate Bay" "thepiratebay" "https://thepiratebay.org/"

    # TorrentGalaxy
    add_prowlarr_indexer "TorrentGalaxy" "torrentgalaxyclone" "https://torrentgalaxy.info/"

    # LimeTorrents
    add_prowlarr_indexer "LimeTorrents" "limetorrents" "https://www.limetorrents.fun/" "Cardigann" "CardigannSettings" ',{"name":"downloadlink","value":1},{"name":"downloadlink2","value":0},{"name":"sort","value":0}'

    # 1337x — often behind Cloudflare, may fail
    add_prowlarr_indexer "1337x" "1337x" "https://1337x.to/" "Cardigann" "CardigannSettings" ',{"name":"downloadlink","value":0},{"name":"downloadlink2","value":1},{"name":"sort","value":2},{"name":"type","value":1}'

    log "Prowlarr → indexer setup complete"
else
    log "Prowlarr → $EXISTING_INDEXERS indexers already configured (skipped)"
fi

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
            sed -i.bak "s|^PLEX_TOKEN=.*|PLEX_TOKEN=$PLEX_TOKEN|" "$SCRIPT_DIR/.env" && rm -f "$SCRIPT_DIR/.env.bak"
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

# ─────────────────────────────────────────────
# 8a. Create Plex libraries (Movies + TV Shows)
# Required before Radarr/Sonarr "Connect → Plex" can be wired — the
# connector validates that a matching library type exists on the server.
# ─────────────────────────────────────────────
if [ -n "$PLEX_TOKEN" ]; then
    add_plex_library() {
        local lib_name="$1" lib_type="$2" lib_agent="$3" lib_scanner="$4" lib_locations="$5"
        local lib_name_url="${lib_name// /+}"
        EXISTING_LIB=$(curl -s "http://localhost:32400/library/sections?X-Plex-Token=$PLEX_TOKEN" \
            | grep -c "type=\"$lib_type\"" || true)
        if [ "$EXISTING_LIB" = "0" ]; then
            # Retry up to 5 times: Plex sometimes returns 403 right after a fresh
            # claim while the server is still finalizing authorization.
            local HTTP_CODE=""
            for _try in 1 2 3 4 5; do
                HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" -X POST \
                    "http://localhost:32400/library/sections?name=$lib_name_url&type=$lib_type&agent=$lib_agent&scanner=$lib_scanner&language=en-US&$lib_locations&X-Plex-Token=$PLEX_TOKEN")
                [ "$HTTP_CODE" = "201" ] && break
                sleep 5
            done
            if [ "$HTTP_CODE" = "201" ]; then
                log "Plex → $lib_name library created"
            else
                warn "Plex → $lib_name library creation returned HTTP $HTTP_CODE after retries"
            fi
        else
            log "Plex → $lib_name library already exists (skipped)"
        fi
    }
    add_plex_library "Movies"   "movie" "tv.plex.agents.movie"  "Plex+Movie"     "location=%2Fmovies&location=%2Fdownloads"
    add_plex_library "TV Shows" "show"  "tv.plex.agents.series" "Plex+TV+Series" "location=%2Ftv&location=%2Fdownloads"
fi

# ─────────────────────────────────────────────
# 8a2. Enable Plex hardware (Intel Quick Sync) transcoding
# Software transcoding OOM-killed the stack on this 1.7 GB NAS; HW transcoding
# offloads to the iGPU (/dev/dri, mapped in docker-compose.yml) and uses little
# RAM/CPU. Requires Plex Pass. Note: on first enable Plex downloads the Intel
# VAAPI driver, so it needs one restart before HW transcoding actually engages.
# ─────────────────────────────────────────────
if [ -n "$PLEX_TOKEN" ]; then
    curl -s -X PUT "http://localhost:32400/:/prefs?HardwareAcceleratedCodecs=1&TranscoderCanOnlyRemuxVideo=0&X-Plex-Token=$PLEX_TOKEN" >/dev/null
    log "Plex → hardware transcoding enabled (Intel Quick Sync; needs Plex Pass)"
    docker restart plex >/dev/null 2>&1 && log "Plex → restarted to load VAAPI driver"
fi

# ─────────────────────────────────────────────
# 8b. Connect Radarr + Sonarr to Plex (auto library scan on import/delete)
# ─────────────────────────────────────────────
if [ -n "$PLEX_TOKEN" ]; then
    add_plex_connection() {
        local svc_name="$1" svc_port="$2" svc_key="$3" svc_events="$4"
        EXISTING_PLEX=$(curl -s "http://localhost:$svc_port/api/v3/notification" \
            -H "X-Api-Key: $svc_key" | python3 -c "
import sys,json
print(len([n for n in json.load(sys.stdin) if n['implementation'] == 'PlexServer']))
" 2>/dev/null)
        if [ "$EXISTING_PLEX" = "0" ]; then
            HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" -X POST "http://localhost:$svc_port/api/v3/notification" \
                -H "X-Api-Key: $svc_key" \
                -H "Content-Type: application/json" \
                -d "{
                    \"name\": \"Plex\",
                    \"implementation\": \"PlexServer\",
                    \"configContract\": \"PlexServerSettings\",
                    \"onDownload\": true,
                    \"onUpgrade\": true,
                    $svc_events
                    \"fields\": [
                        {\"name\": \"host\", \"value\": \"plex\"},
                        {\"name\": \"port\", \"value\": 32400},
                        {\"name\": \"useSsl\", \"value\": false},
                        {\"name\": \"authToken\", \"value\": \"$PLEX_TOKEN\"},
                        {\"name\": \"updateLibrary\", \"value\": true}
                    ]
                }")
            if [ "$HTTP_CODE" = "201" ]; then
                log "$svc_name → Plex library sync enabled"
            else
                warn "$svc_name → Plex connection failed (HTTP $HTTP_CODE) — check that Plex libraries exist"
            fi
        else
            log "$svc_name → Plex already connected (skipped)"
        fi
    }
    add_plex_connection "Radarr" "7878" "$RADARR_KEY" '"onMovieDelete": true, "onMovieFileDelete": true,'
    add_plex_connection "Sonarr" "8989" "$SONARR_KEY" '"onSeriesDelete": true, "onEpisodeFileDelete": true,'
else
    warn "Skipping Radarr/Sonarr → Plex wiring (no PLEX_TOKEN)"
fi

# ─────────────────────────────────────────────
# 9. Restart Monitor (Telegram bot)
#   Searcharr was retired 2026-07-17: two bots polling getUpdates on one
#   Telegram token 409-conflict each other and randomly split commands,
#   breaking add flows. Monitor is the single bot; remove any leftover
#   searcharr container so it can't steal updates.
# ─────────────────────────────────────────────
echo ""
info "Restarting Telegram bot (monitor)..."
if docker ps -a --format '{{.Names}}' | grep -q '^searcharr$'; then
    docker rm -f searcharr >/dev/null 2>&1
    log "Removed retired searcharr container (conflicting Telegram poller)"
fi
docker compose up -d --build --force-recreate monitor >/dev/null 2>&1

for _try in $(seq 1 12); do
    sleep 5
    MONITOR_STATUS=$(docker compose ps monitor --format json 2>/dev/null | python3 -c "import sys,json; print(json.load(sys.stdin).get('State','unknown'))" 2>/dev/null || echo "unknown")
    [ "$MONITOR_STATUS" = "running" ] && break
done

if [ "$MONITOR_STATUS" = "running" ]; then
    log "Monitor bot running (/movie /show /season /downloads + HTTP API :8787 + notifications)"
else
    warn "Monitor may still be starting"
fi

# Register Telegram bot commands + description
if [ -n "$TELEGRAM_BOT_TOKEN" ]; then
    curl -sf -X POST "https://api.telegram.org/bot$TELEGRAM_BOT_TOKEN/setMyCommands" \
        -H "Content-Type: application/json" \
        -d '{
            "commands": [
                {"command": "movie", "description": "Search and add a movie"},
                {"command": "show", "description": "Search and add a TV show"},
                {"command": "season", "description": "Download more seasons for a show"},
                {"command": "downloads", "description": "Show active downloads"},
                {"command": "help", "description": "Show available commands"}
            ]
        }' >/dev/null 2>&1
    # Every service has its own tailnet node (ts-* sidecars): https://<service>.<tailnet>.
    TS_HOST=$(/var/packages/Tailscale/target/bin/tailscale status --json 2>/dev/null \
        | python3 -c "import sys,json; print(json.load(sys.stdin)['Self']['DNSName'].rstrip('.'))" 2>/dev/null || true)
    TS_HOST="${TS_HOST:-${TAILSCALE_HOST:-synas.taileb2294.ts.net}}"
    TAILNET="${TS_HOST#*.}"
    # The description and short description are NOT set here: bot.py sets both
    # on every start (register_commands), so anything written here is overwritten
    # the next time the monitor container restarts. One owner avoids the drift.
    log "Telegram bot commands registered"

    # Send startup message
    if [ -n "$TELEGRAM_CHAT_ID" ]; then
        MSG="🎬 <b>Media Stack is ready!</b>\n\n"
        MSG="${MSG}<b>Commands:</b>\n"
        MSG="${MSG}/movie — search and add a movie\n"
        MSG="${MSG}/show — search and add a TV show\n"
        MSG="${MSG}/season — download more seasons\n"
        MSG="${MSG}/downloads — active downloads\n\n"
        MSG="${MSG}You'll get automatic notifications when downloads start, are ready to stream (5%), and complete.\n\n"
        MSG="${MSG}<b>Services</b> (Tailscale, no login):\n"
        MSG="${MSG}• Plex: https://plex.${TAILNET}/web\n"
        MSG="${MSG}• Jellyfin: https://jellyfin.${TAILNET}\n"
        MSG="${MSG}• Radarr: https://radarr.${TAILNET}\n"
        MSG="${MSG}• Sonarr: https://sonarr.${TAILNET}\n"
        MSG="${MSG}• qBittorrent: https://qbittorrent.${TAILNET}\n"
        MSG="${MSG}• Prowlarr: https://prowlarr.${TAILNET}\n\n"
        MSG="${MSG}<b>Tip:</b> Register first with /start ${MEDIA_PASS}"
        curl -sf -X POST "https://api.telegram.org/bot$TELEGRAM_BOT_TOKEN/sendMessage" \
            -H "Content-Type: application/json" \
            -d "{\"chat_id\": \"$TELEGRAM_CHAT_ID\", \"text\": \"$MSG\", \"parse_mode\": \"HTML\"}" >/dev/null 2>&1
        log "Telegram startup message sent"
    fi
fi

# ─────────────────────────────────────────────
# 10. Verify VPN
# ─────────────────────────────────────────────
echo ""
info "Verifying VPN routing..."
VPN_IP=$(docker exec gluetun wget -qO- https://api.ipify.org 2>/dev/null || echo "failed")
QB_IP=$(docker exec qbittorrent curl -sf https://api.ipify.org 2>/dev/null || echo "failed")
REAL_IP=$(curl -sf https://api.ipify.org 2>/dev/null || echo "unknown")

if [ "$VPN_IP" != "failed" ] && [ "$VPN_IP" != "$REAL_IP" ]; then
    log "VPN is working: $VPN_IP (your real IP: $REAL_IP)"
else
    err "VPN may not be working! VPN IP: $VPN_IP, Real IP: $REAL_IP"
fi

if [ "$QB_IP" = "$VPN_IP" ]; then
    log "qBittorrent is routing through VPN"
else
    err "qBittorrent may not be routing through VPN! QB IP: $QB_IP, VPN IP: $VPN_IP"
fi

# ─────────────────────────────────────────────
# 11. Boot recovery (systemd) — Synology/Linux only
#   qBittorrent (network_mode: service:gluetun) does not come back after a
#   reboot: Docker restart policies ignore depends_on ordering, so qbittorrent
#   starts before gluetun is healthy and dies (chronic 40h-outage bug,
#   fixed 2026-07-15). A timer re-runs `compose up -d` at boot and every
#   5 min, which brings the stack up in proper dependency order and
#   recreates qbittorrent whenever gluetun has been recreated.
# ─────────────────────────────────────────────
echo ""
if command -v systemctl >/dev/null 2>&1 && [ -d /etc/systemd/system ] && [ "$(id -u)" = "0" ]; then
    info "Installing boot recovery service..."
    STACK_DIR="$(cd "$(dirname "$0")" && pwd)"
    chmod +x "$STACK_DIR/boot-recover-mediastack.sh"
    # Service + timer (boot and every 5 min) rather than a one-shot at boot:
    # on 2026-11-23 the one-shot fired before /volume2 was mounted (203/EXEC)
    # and never retried; it also can't catch gluetun being recreated later.
    # ConditionPathExists makes an early tick skip instead of fail.
    cat > /etc/systemd/system/mediastack-boot.service <<EOF
[Unit]
Description=Mediastack watchdog (compose up -d: restarts dead services, reattaches qBittorrent to gluetun)
After=pkg-ContainerManager-dockerd.service network-online.target
Wants=network-online.target
ConditionPathExists=$STACK_DIR/boot-recover-mediastack.sh

[Service]
Type=oneshot
ExecStart=/bin/sh $STACK_DIR/boot-recover-mediastack.sh
EOF
    cat > /etc/systemd/system/mediastack-boot.timer <<EOF
[Unit]
Description=Run mediastack watchdog at boot and every 5 minutes

[Timer]
OnBootSec=2min
OnUnitInactiveSec=5min

[Install]
WantedBy=timers.target
EOF
    systemctl daemon-reload
    systemctl disable mediastack-boot.service >/dev/null 2>&1  # now driven by the timer
    systemctl enable mediastack-boot.timer >/dev/null 2>&1  # DSM systemd has no --now
    systemctl start mediastack-boot.timer
    log "Watchdog installed (mediastack-boot.timer → $STACK_DIR/boot-recover-mediastack.sh every 5 min)"
else
    warn "Skipping boot recovery install (needs root + systemd; on Synology run setup.sh as root)"
fi

# ─────────────────────────────────────────────
# 12. Inotify limits (Synology/Linux only)
#   Stock DSM default (8192 watches / 128 instances) gets exhausted by
#   Docker + the arr-stack + Plex sharing one system-wide pool. When that
#   happens, Plex's EasyAudioEncoder (multichannel audio downmix, used by
#   downloads/Sync and by Loudness/Intro-marker analysis) silently never
#   sees the files it's watching for and hangs forever retrying "EAE
#   timeout! EAE not running, or wrong folder?" every 5s. Plex's own
#   library file-watcher (auto-scan on change) depends on the same pool
#   too. Fixed 2026-09-14.
# ─────────────────────────────────────────────
echo ""
if [ "$(id -u)" = "0" ] && command -v sysctl >/dev/null 2>&1; then
    info "Raising inotify limits..."
    mkdir -p /etc/sysctl.d
    cat > /etc/sysctl.d/99-mediastack-inotify.conf <<EOF
# Plex EasyAudioEncoder (EAE) and Plex's library file-watcher both need
# inotify headroom on a box also running Docker + the arr-stack. See
# setup.sh section 12 for context.
fs.inotify.max_user_watches=524288
fs.inotify.max_user_instances=1024
fs.inotify.max_queued_events=65536
EOF
    sysctl --system >/dev/null 2>&1
    log "Inotify limits raised and persisted (/etc/sysctl.d/99-mediastack-inotify.conf)"
else
    warn "Skipping inotify limit fix (needs root + sysctl; on Synology run setup.sh as root)"
fi

# ─────────────────────────────────────────────
# Summary
# ─────────────────────────────────────────────
echo ""
echo "============================================"
echo "  Setup Complete!"
echo "============================================"
echo ""
echo "  Web UIs:      no login (Tailscale/LAN only — nothing is port-forwarded)"
echo "  Telegram bot: register with /start $MEDIA_PASS"
echo ""
echo "  Services:"
echo "    Radarr:       http://localhost:7878"
echo "    qBittorrent:  http://localhost:8080"
echo "    Prowlarr:     http://localhost:9696"
echo "    Plex:         http://localhost:32400/web"
echo "    Jellyfin:     http://localhost:8096 (watch-together / SyncPlay)"
echo "    Monitor:      Telegram bot (/movie /show /season /downloads) + notifications"
echo "    Bot API:      http://localhost:8787  (auth: BOT_API_TOKEN in .env)"
echo ""
echo "  API Keys:"
echo "    Radarr:   $RADARR_KEY"
echo "    Prowlarr: $PROWLARR_KEY"
echo ""
if [ -z "$TELEGRAM_CHAT_ID" ]; then
    echo -e "  ${YELLOW}TODO:${NC}"
    echo "    1. Get your Telegram chat ID: message @userinfobot on Telegram"
    echo "    2. Add TELEGRAM_CHAT_ID=<your-id> to .env"
    echo "    3. Re-run this script to enable Telegram notifications"
    echo ""
fi
echo "  Try it:"
echo "    1. Send /movie Interstellar"
echo "    2. Send /show Breaking Bad"
echo ""
