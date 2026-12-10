# Synology Media Stack

Text a movie title on Telegram → auto-download via VPN → stream on Plex.

## How It Works

```
You (Telegram)  or  Grok / LLM assistant (HTTP or MCP)
  │
  ├─→ Telegram: /movie Interstellar   (or /show, /season)
  │     └─→ Monitor bot searches Radarr/Sonarr → shows results with posters → you pick one
  │
  ├─→ Assistant: search_media → request_media → get_request_status
  │     └─→ Same monitor helpers (Radarr/Sonarr add + search) over an authenticated API
  │
  ├─→ Radarr finds torrents via Prowlarr indexers
  │     └─→ Sends to qBittorrent (routed through VPN)
  │
  ├─→ Monitor notifies you on Telegram:
  │     📥 "Download started"
  │     ▶️ "Ready to stream" (at 5%)
  │     ⏳ "Still downloading" (at 10 min)
  │     ✅ "Download complete"
  │     🔴 "Service is down" (health alerts)
  │
  └─→ Watch on Plex (even while downloading — sequential download)
```

## Services

| Service | What it does | Port |
|---------|-------------|------|
| **Gluetun** | VPN gateway with kill-switch (WireGuard/Surfshark). Only qBittorrent routes through it. | — |
| **qBittorrent** | Torrent client. Sequential download + first/last piece priority so you can stream while downloading. | 8080 |
| **Radarr** | Movie manager. Monitors wanted movies, searches indexers every 6 hours, sends downloads to qBittorrent. HD-1080p quality profile with 5.1/Atmos audio preference. No renaming (avoids interrupting streams). | 7878 |
| **Sonarr** | TV show manager. Same as Radarr but for series. Downloads episodes sequentially. | 8989 |
| **Prowlarr** | Indexer manager. Searches across Knaben, YTS, TPB, TorrentGalaxy, LimeTorrents. Auto-syncs indexers to Radarr and Sonarr. | 9696 |
| **Plex** | Media server for streaming. Movies and TV shows playable while still downloading (sequential download). Direct play preferred. Hardware transcoding requires **Plex Pass** (Jellyfin offered this free — see Hardware Transcoding section). | 32400 |
| **Jellyfin** | Second media server, used for SyncPlay watch-together sessions with friends. QSV hardware transcoding enabled. Remote access via Tailscale: `http://synas.taileb2294.ts.net:8096` (or `http://100.75.249.0:8096` by tailnet IP). | 8096 |
| **Monitor** | Telegram bot + download tracker + authenticated HTTP/MCP API for Grok/LLM assistants. `/movie <title>`, `/show <title>`, `/season`, `/downloads` with poster images. Sends notifications at milestones (0%, 5%, 10min, 100%). Health checks every 2 minutes — alerts if any service goes down, notifies when it recovers. Bot API reuses the same Radarr/Sonarr add path as Telegram. *(Replaced Searcharr 2026-07-17 — two bots on one Telegram token 409-conflict and randomly split commands.)* | 8787 |
| **Watchtower** | Auto-updates all container images weekly (Sunday 4 AM). Sends Telegram notification when containers are updated. Scoped to this project only. | — |

## Local Setup (Testing on Your Computer)

### Prerequisites
- Docker + Docker Compose
- A Surfshark VPN account with WireGuard keys
- A Telegram bot token (from [@BotFather](https://t.me/BotFather))
- Your Telegram chat ID (send `/start` to [@userinfobot](https://t.me/userinfobot))

### Quick Start

```bash
cp .env.example .env
# Edit .env with your values

docker compose up -d --build
./setup.sh
```

The setup script configures everything automatically and is idempotent (safe to re-run).

**First-run note for Plex:** `setup.sh` will prompt you for a `PLEX_CLAIM` token. Get one from https://plex.tv/claim **right before running the script** — the token expires 4 minutes after you generate it. After Plex consumes the claim, `setup.sh` automatically extracts the persistent server token from `Preferences.xml` and writes it to `.env` as `PLEX_TOKEN` (used by the monitor for library scans and by Radarr/Sonarr for Connect notifications). Plex auto-detects your Movies, TV, and Downloads libraries from the mounted volumes — no manual library setup needed.

## Synology DS220+ Deployment

### Prerequisites

1. **Container Manager** installed from Package Center
2. **SSH enabled**: DSM → Control Panel → Terminal & SNMP → Enable SSH
3. **User home enabled**: DSM → Control Panel → User & Group → Advanced → Enable user home service

### Step-by-Step NAS Deployment

#### 1. Set up SSH access

From your computer:
```bash
ssh-copy-id <your-dsm-user>@<nas-ip-or-hostname>
```

Then copy your key to root (needed for Docker):
```bash
ssh -t <your-dsm-user>@<nas-ip> "sudo sh -c 'mkdir -p /root/.ssh && cp /var/services/homes/<your-dsm-user>/.ssh/authorized_keys /root/.ssh/authorized_keys'"
```

Verify: `ssh root@<nas-ip> echo "ok"`

#### 2. Create the TUN device (required for VPN)

Synology doesn't have `/dev/net/tun` by default. Create it and make it persist across reboots:

```bash
ssh root@<nas-ip> 'mkdir -p /dev/net && mknod /dev/net/tun c 10 200 && chmod 600 /dev/net/tun'
```

Create a boot script so it survives reboots:
```bash
ssh root@<nas-ip> 'cat > /usr/local/etc/rc.d/tun.sh << "EOF"
#!/bin/sh
if [ ! -c /dev/net/tun ]; then
    mkdir -p /dev/net
    mknod /dev/net/tun c 10 200
    chmod 600 /dev/net/tun
fi
EOF
chmod +x /usr/local/etc/rc.d/tun.sh'
```

#### 3. Create directories

Adjust `volume1`/`volume2` to match your NAS:
```bash
ssh root@<nas-ip> '
VOLUME=/volume2
mkdir -p $VOLUME/docker/mediastack/config/{gluetun,qbittorrent,radarr,sonarr,prowlarr,plex}
mkdir -p $VOLUME/docker/mediastack/monitor
mkdir -p $VOLUME/media/movies
'
```

#### 4. Copy project files

No git on Synology, so copy files directly:
```bash
NAS=root@<nas-ip>
DEST=/volume2/docker/mediastack

for f in .env.example docker-compose.yml setup.sh README.md boot-recover-mediastack.sh; do
    cat $f | ssh $NAS "cat > $DEST/$f"
done
for f in Dockerfile start.py monitor.py bot.py media.py api.py; do
    cat monitor/$f | ssh $NAS "cat > $DEST/monitor/$f"
done
ssh $NAS "chmod +x $DEST/setup.sh $DEST/boot-recover-mediastack.sh"
```

#### 5. Create .env and switch volume paths

```bash
ssh root@<nas-ip> 'cd /volume2/docker/mediastack && cp .env.example .env'
# Edit .env on the NAS with your values (vi, nano, or File Station)
```

Switch docker-compose.yml to NAS paths (replace `volume1` with your volume):
```bash
ssh root@<nas-ip> "cd /volume2/docker/mediastack && sed -i \
  -e 's|^\( *\)- \./config/|#\1- ./config/|' \
  -e 's|^\( *\)- \./media/|#\1- ./media/|' \
  -e 's|# - /volume1/|- /volume2/|g' \
  docker-compose.yml"
```

#### 6. Set permissions

Find your PUID/PGID (run `id <your-dsm-user>` — typically `uid=1026 gid=100`):
```bash
ssh root@<nas-ip> 'chown -R 1026:100 /volume2/docker/mediastack/config /volume2/media && chmod -R 755 /volume2/docker/mediastack/config'
```

#### 7. Start and configure

```bash
ssh root@<nas-ip> 'cd /volume2/docker/mediastack && /usr/local/bin/docker compose up -d --build'
ssh root@<nas-ip> 'cd /volume2/docker/mediastack && PATH="/usr/local/bin:$PATH" bash setup.sh'
```

#### 8. Verify

Services should be accessible at:

| Service | URL (LAN) | URL (Tailscale) |
|---------|-----------|-----------------|
| Plex | `http://<nas-ip>:32400/web` | `http://synas.taileb2294.ts.net:32400/web` |
| Jellyfin | `http://<nas-ip>:8096` | `http://synas.taileb2294.ts.net:8096` |
| Radarr | `http://<nas-ip>:7878` | `http://synas.taileb2294.ts.net:7878` |
| Sonarr | `http://<nas-ip>:8989` | `http://synas.taileb2294.ts.net:8989` |
| qBittorrent | `http://<nas-ip>:8080` | `http://synas.taileb2294.ts.net:8080` |
| Prowlarr | `http://<nas-ip>:9696` | `http://synas.taileb2294.ts.net:9696` |
| Bot API | `http://<nas-ip>:8787` | `http://synas.taileb2294.ts.net:8787` — Bearer `BOT_API_TOKEN`; see [Bot integration](#bot-integration) |

**No login.** Radarr, Sonarr, Prowlarr and qBittorrent have authentication
disabled — nothing in this stack is port-forwarded, and remote access is
Tailscale-only, so the login prompt only ever got in the way. See
[Authentication](#authentication) for exactly what that means and what it
does *not* cover (Plex and Jellyfin still use accounts).

Telegram bot: send `/start <MEDIA_PASS>` then `/movie <title>`

### Updating the NAS After Repo Changes

No git on Synology, so re-copy changed files and restart:

```bash
NAS=root@<nas-ip>
DEST=/volume2/docker/mediastack

# Copy updated files (only the ones that changed)
cat docker-compose.yml | ssh $NAS "cat > $DEST/docker-compose.yml"
cat setup.sh | ssh $NAS "cat > $DEST/setup.sh && chmod +x $DEST/setup.sh"
cat monitor/monitor.py | ssh $NAS "cat > $DEST/monitor/monitor.py"
cat monitor/bot.py | ssh $NAS "cat > $DEST/monitor/bot.py"
cat monitor/media.py | ssh $NAS "cat > $DEST/monitor/media.py"
cat monitor/api.py | ssh $NAS "cat > $DEST/monitor/api.py"
cat monitor/start.py | ssh $NAS "cat > $DEST/monitor/start.py"
cat monitor/Dockerfile | ssh $NAS "cat > $DEST/monitor/Dockerfile"

# Rebuild and re-run setup
ssh $NAS "cd $DEST && /usr/local/bin/docker compose up -d --build"
ssh $NAS "cd $DEST && PATH=/usr/local/bin:\$PATH bash setup.sh"
```

Or create a deploy script on your computer:
```bash
#!/bin/bash
NAS=root@<nas-ip>
DEST=/volume2/docker/mediastack

echo "Deploying to NAS..."
for f in docker-compose.yml setup.sh README.md .env.example boot-recover-mediastack.sh; do
    cat "$f" | ssh $NAS "cat > $DEST/$f"
done
for f in Dockerfile start.py monitor.py bot.py media.py api.py; do
    cat monitor/$f | ssh $NAS "cat > $DEST/monitor/$f"
done
ssh $NAS "chmod +x $DEST/setup.sh $DEST/boot-recover-mediastack.sh"
ssh $NAS "cd $DEST && /usr/local/bin/docker compose up -d --build"
ssh $NAS "cd $DEST && PATH=/usr/local/bin:\$PATH bash setup.sh"
echo "Done!"
```

Note: Watchtower handles Docker image updates (Radarr, Plex, etc.) automatically every Sunday at 4 AM. The deploy script is only needed when you change project files (docker-compose.yml, setup.sh, monitor.py, settings.py).

### Hardware Transcoding (Optional, requires Plex Pass)

Plex gates hardware transcoding behind a paid Plex Pass subscription. Without Plex Pass, transcoding falls back to CPU (still works on the DS220+'s Celeron J4025 for one or two 1080p streams). With Plex Pass:

1. Uncomment in `docker-compose.yml` (under the `plex` service):
   ```yaml
   devices:
     - /dev/dri:/dev/dri
   ```
2. In Plex → Settings → Transcoder: enable "Use hardware acceleration when available"
3. Restart Plex (`docker compose restart plex`)

If you don't have Plex Pass and need free hardware transcoding, swap back to Jellyfin: (1) in `docker-compose.yml`, uncomment the disabled Jellyfin block and comment out the Plex block, (2) in the `monitor` service env, swap `PLEX_URL`/`PLEX_TOKEN` for `JELLYFIN_URL=http://jellyfin:8096`, (3) restore the Jellyfin code in `monitor/monitor.py` with `git checkout 973c2bc^ -- monitor/monitor.py` (the commit before the Plex rewrite). The disabled Jellyfin block in `docker-compose.yml` has the same `/dev/dri` device line ready to uncomment.

### Reboot Resilience

- All containers have `restart: unless-stopped` — they auto-start after NAS reboot or crash
- The TUN device boot script (`/usr/local/etc/rc.d/tun.sh`) ensures VPN works after reboot
- Watchtower handles image updates, Container Manager shows status in DSM

## .env Variables

| Variable | Description | Example |
|----------|-------------|---------|
| `PUID` | User ID for file permissions | `1026` (Synology) or `1000` (Linux) |
| `PGID` | Group ID | `100` (Synology) or `1000` (Linux) |
| `TZ` | Timezone | `America/New_York` |
| `VPN_SERVICE_PROVIDER` | VPN provider | `surfshark` |
| `VPN_TYPE` | VPN protocol | `wireguard` |
| `WIREGUARD_PRIVATE_KEY` | From Surfshark manual setup page | Base64 string |
| `WIREGUARD_ADDRESSES` | From Surfshark .conf file | `10.14.0.2/16` |
| `SERVER_COUNTRIES` | VPN server location | `United States` |
| `MEDIA_USER` | qBittorrent WebUI username (unused in practice — auth is bypassed) | `admin` |
| `MEDIA_PASS` | qBittorrent WebUI password **and** the Telegram bot's `/start` password | `mediastack2026` |
| `TAILSCALE_HOST` | Tailnet name of the NAS; the bot uses it for the URLs it hands out | `synas.taileb2294.ts.net` |
| `TELEGRAM_BOT_TOKEN` | From @BotFather | `123456:ABC-DEF` |
| `TELEGRAM_CHAT_ID` | From @userinfobot | `123456789` |
| `BOT_API_TOKEN` | Shared secret for the HTTP/MCP bot API (port 8787). Never commit. | Auto-generated by `setup.sh`, or `openssl rand -hex 32` |
| `TS_AUTHKEY` | Reusable Tailscale auth key for the `ts-*` sidecars (including Funnel for the bot API) | Leave empty until you generate one |
| `RADARR_API_KEY` | Auto-filled by setup.sh | Leave empty |
| `LAN_SUBNET` | Your local network CIDR | `192.168.1.0/24` |

## Service Hostnames (Tailscale sidecars)

Each service has its own tailnet node, so it gets a real hostname instead of a
port number:

| Service | URL | Backend |
|---------|-----|---------|
| Plex | `https://plex.taileb2294.ts.net` | `plex:32400` |
| Jellyfin | `https://jellyfin.taileb2294.ts.net` | `jellyfin:8096` |
| qBittorrent | `https://qbittorrent.taileb2294.ts.net` | `gluetun:8080` |
| Radarr | `https://radarr.taileb2294.ts.net` | `radarr:7878` |
| Sonarr | `https://sonarr.taileb2294.ts.net` | `sonarr:8989` |
| Prowlarr | `https://prowlarr.taileb2294.ts.net` | `prowlarr:9696` |

Real HTTPS — Tailscale issues the certs, no browser warnings.

**Why one node per service.** MagicDNS resolves node names and nothing else;
Tailscale has no custom DNS records, so `radarr.synas.taileb2294.ts.net` can't
exist. A hostname per service therefore means a tailnet node per service. Each
`ts-*` sidecar runs in userspace mode (no `NET_ADMIN`, no `/dev/net/tun`) and
reverse-proxies over the mediastack bridge via `TS_SERVE_CONFIG`
(`config/tailscale/serve/<name>.json`). The apps are untouched: `prowlarr` →
`radarr`, `monitor` → `sonarr` and every published port still work as before,
so `http://synas.taileb2294.ts.net:7878` keeps working alongside the new name.

Three things worth knowing:

- **Friends' shares don't carry over.** Sharing is per node. Anyone you shared
  the `synas` node with (Jellyfin watch-together) sees only that node — they'll
  keep using `synas.taileb2294.ts.net:8096` unless you also share
  `jellyfin.taileb2294.ts.net` with them.
- **Plex and Jellyfin apps still use IP:port.** The new names serve the web UIs
  fine, but Plex clients, Swiftfin and the Chromecast connect directly by
  address — leave Plex's `customConnections` alone.
- **Node key expiry.** Untagged nodes go offline when their key expires
  (default 180 days). Register them with a tagged auth key, or disable key
  expiry for the six nodes in the admin console.

### Adding a service

1. Drop a serve config in `config/tailscale/serve/<name>.json` — copy an
   existing one and change the `Proxy` target.
2. Add a `ts-<name>` block to `docker-compose.yml` (copy `ts-radarr`, change
   `TS_HOSTNAME`, `TS_SERVE_CONFIG` and the state volume).
3. Create the state dir first — DSM's Docker won't create bind-mount targets:
   `mkdir -p config/tailscale/state/<name>`.
4. `docker compose up -d ts-<name>`.

**Don't set `hostname:` on a sidecar.** `TS_HOSTNAME` is what names the tailnet
node; a Docker `hostname:` matching the backend (`hostname: radarr` on
`ts-radarr`) makes Docker's DNS resolve `radarr` to the *sidecar*, so it
proxies to its own port 7878 and every request 502s.

## Authentication

The web UIs have no login. This is deliberate, and it rests entirely on the
network design: no port on this stack is forwarded from the router, so the
only ways in are the LAN and the tailnet.

| Service | Auth | How |
|---------|------|-----|
| Radarr / Sonarr / Prowlarr | none | `authenticationMethod = external` |
| qBittorrent | none from LAN/tailnet | `bypass_auth_subnet_whitelist` |
| Plex | Plex account | can't be disabled — account-based by design |
| Jellyfin | Jellyfin account | can't be disabled; friends have their own users |
| Telegram bot | `/start <MEDIA_PASS>` | **kept** — the bot *is* internet-facing |

Two things are worth being clear about:

- `authenticationRequired = disabledForLocalAddresses` is **not** enough for
  Tailscale. The \*arr apps count 10/8, 172.16/12 and 192.168/16 as "local";
  Tailscale hands out 100.64.0.0/10, which they treat as remote and prompt
  for. `external` is what actually removes the prompt.
- qBittorrent has no "no auth" switch, so the subnet whitelist does the job:
  `127.0.0.0/8, 192.168.0.0/16, 172.16.0.0/12, 10.0.0.0/8, 100.64.0.0/10`.
  A password is still set, so a request from anywhere else is still refused.

This also means **anything on the LAN gets in unauthenticated** — a guest on
the wifi, an IoT device, a roommate. That is the trade being made. If the LAN
ever stops being trusted, drop `192.168.0.0/16` from the qBittorrent
whitelist and put the \*arr apps back on `forms`.

API keys are unaffected: Radarr/Sonarr/Prowlarr still require `X-Api-Key`
for API calls, which is what the monitor bot uses.

## Network Design

- **Only qBittorrent** routes through Gluetun VPN (`network_mode: service:gluetun`)
- All other services run on the `mediastack` Docker bridge network
- Gluetun firewall: `FIREWALL_INPUT_PORTS=8080` (qBittorrent WebUI), `FIREWALL_VPN_INPUT_PORTS=6881` (torrent traffic)
- `FIREWALL_OUTBOUND_SUBNETS` allows Radarr on the LAN to reach qBittorrent through Gluetun
- Radarr connects to qBittorrent using host `gluetun` (they share a network namespace)

## Quality Profile

Movies are downloaded as **HD-1080p** with good audio preference:
- Allowed: WEBDL-1080p, WEBRip-1080p, Bluray-1080p, Remux-1080p
- Cutoff: Bluray-1080p (upgrades allowed)
- Custom format: +100 score for 5.1, 7.1, DTS-HD MA, TrueHD, Dolby Atmos
- Sequential download + first/last piece priority (stream while downloading)

## Telegram Bot

**Monitor** is the single Telegram bot (Searcharr was retired 2026-07-17 — two bots
polling `getUpdates` on one token 409-conflict each other and randomly split
commands/callbacks, which broke multi-step add flows):

| Command | Description |
|---------|-------------|
| `/movie <title>` | Search and add a movie (poster results, pick one) |
| `/show <title>` | Search and add a TV show, then pick a season |
| `/season <title>` | Download more seasons of an existing show |
| `/downloads` | Show active downloads |
| `/help` | Show available commands |

It also sends automatic notifications (no commands needed):
- 📥 Download started (with file size)
- ▶️ Ready to stream (at 5% — enough for sequential playback)
- ⏳ Still downloading (after 10 minutes)
- ✅ Download complete
- 🔴 Service down alert (after 30s of downtime)
- ✅ Service recovered

## Bot integration

A second request path for an outside AI assistant (or any HTTP/MCP client). It is an authenticated HTTP API on the **monitor** container (`monitor/api.py`, helpers in `monitor/media.py`) that uses the **same** Radarr/Sonarr add path as Telegram. `/movie` `/show` `/season` and the download notifications are unchanged — both flows end at Radarr/Sonarr → qBittorrent (routed through Gluetun).

Typical assistant flow: **search** → pick the right `tmdbId` / `tvdbId` → **request** → poll **status**. Telegram still notifies at start / 5% / complete.

### Server setup

The API listens on port **8787** (`BOT_API_PORT` in compose, published as `8787:8787`). `BOT_API_TOKEN` is the shared secret.

**Generate the token.** `setup.sh` creates one if missing (`openssl rand -hex 32`) and writes it to `.env`, then recreates **monitor** so the env is picked up. Or set it yourself:

```bash
openssl rand -hex 32
# paste into .env as BOT_API_TOKEN=...
docker compose up -d --force-recreate monitor
```

Confirm (no auth required):

```bash
curl -s http://<nas-ip>:8787/health
# {"ok": true, "service": "mediastack-bot-api", "authConfigured": true}
```

If `BOT_API_TOKEN` is empty, `/health` reports `"authConfigured": false` and every other route returns `503`; Telegram still works.

**Expose it to an outside bot.** Do **not** port-forward 8787 on the router. LAN (`http://<nas-ip>:8787`) and the tailnet work as-is. For a cloud assistant that is not on the tailnet, this stack ships a dedicated Funnel sidecar (`ts-mediabot` in `docker-compose.yml`): it reverse-proxies **only** to `monitor:8787` (`config/tailscale/serve/mediabot.json`, `AllowFunnel: true`). Other `ts-*` sidecars stay tailnet-only. Funnel must be allowed for that node in the tailnet ACL (`nodeAttrs` `"funnel"`). Point the bot at `https://<your-host>.ts.net` — still requires `BOT_API_TOKEN`. If the node will not register, `TS_AUTHKEY` in `.env` is expired or revoked; generate a new reusable key.

```bash
export BOT_API_URL=https://<your-host>.ts.net   # Funnel; or http://<nas-ip>:8787 on the LAN
export BOT_API_TOKEN=...                       # from .env — never commit
```

If DSM's firewall is on, allow TCP **8787** from LAN/Tailscale, not from WAN.

### Auth

Every route except `GET /health` requires:

```
Authorization: Bearer <BOT_API_TOKEN>
```

`X-Api-Key: <BOT_API_TOKEN>` is also accepted. Wrong or missing token → `401`. Requests are rate-limited (60 per minute per IP).

### REST endpoints

Search movies, shows, or both (`type=movie|show|all`, default `all`; `limit` 1–20, default 8). Candidates include `title`, `year`, `tmdbId` / `tvdbId`, `imdbId`, network, overview, poster, `inLibrary`, and season numbers for shows. Matching is by catalogue title — leave out channel names ("bbc", "netflix"). `q` also accepts exact id lookups: `tmdb:157336` (movies), `tvdb:81189` (shows), `imdb:tt0903747` (either):

```bash
curl -s -H "Authorization: Bearer $BOT_API_TOKEN" \
  "$BOT_API_URL/api/v1/search?q=Interstellar&type=movie&limit=8"

curl -s -H "Authorization: Bearer $BOT_API_TOKEN" \
  "$BOT_API_URL/api/v1/search?q=tmdb:157336&type=movie"

curl -s -H "Authorization: Bearer $BOT_API_TOKEN" \
  "$BOT_API_URL/api/v1/search?q=tvdb:81189&type=show"
```

Request a movie by TMDB id (starts the Radarr search → qBittorrent download):

```bash
curl -s -X POST -H "Authorization: Bearer $BOT_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"type":"movie","tmdbId":157336}' \
  "$BOT_API_URL/api/v1/request"
```

Request a show by TVDB id. Omit `seasons` to add it without downloading; pass a list of season numbers or `"all"`:

```bash
curl -s -X POST -H "Authorization: Bearer $BOT_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"type":"show","tvdbId":81189,"seasons":[1]}' \
  "$BOT_API_URL/api/v1/request"

curl -s -X POST -H "Authorization: Bearer $BOT_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"type":"show","tvdbId":81189,"seasons":"all"}' \
  "$BOT_API_URL/api/v1/request"
```

Status of a title, or all active qBittorrent downloads if no id is given:

```bash
curl -s -H "Authorization: Bearer $BOT_API_TOKEN" \
  "$BOT_API_URL/api/v1/status?type=movie&tmdbId=157336"

curl -s -H "Authorization: Bearer $BOT_API_TOKEN" \
  "$BOT_API_URL/api/v1/downloads"
```

Delete a movie, a whole show, or specific seasons. Files are removed from disk (and Plex), in-progress downloads for it are cancelled, deleted seasons are unmonitored so they don't come back. **Two calls:** the first (no `confirm`) deletes nothing and returns a preview plus a `confirm` code; the second, with that code, deletes. The code only matches the exact preview — if the title's files or downloads change in between, preview again:

```bash
curl -s -X POST -H "Authorization: Bearer $BOT_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"type":"show","tvdbId":81189,"seasons":[1]}' \
  "$BOT_API_URL/api/v1/delete"

curl -s -X POST -H "Authorization: Bearer $BOT_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"type":"show","tvdbId":81189,"seasons":[1],"confirm":"<code-from-preview>"}' \
  "$BOT_API_URL/api/v1/delete"
```

### MCP endpoint and tools

`POST /mcp` (also `/api/v1/mcp`) is a small JSON-RPC MCP server (`initialize`, `tools/list`, `tools/call`, `ping`) with the same Bearer auth. Wire the assistant to `https://<your-host>.ts.net/mcp` (or `http://<nas-ip>:8787/mcp` on the LAN).

| Tool | What it does |
|------|----------------|
| `search_media` | `query`, optional `type` (`movie` / `show` / `all`), optional `limit` |
| `request_media` | `type` + `tmdbId` (movie) or `tvdbId` (show); optional `seasons` (list or `"all"`) |
| `get_request_status` | `type` + id, or no args for active downloads |
| `delete_media` | `type` + id, optional `seasons` (shows); preview first, then again with the returned `confirm` code |

```bash
curl -s -X POST -H "Authorization: Bearer $BOT_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"search_media","arguments":{"query":"The Bear","type":"show"}}}' \
  "$BOT_API_URL/mcp"
```

### Separate TMDB setup for the bot (recommended)

Broad name searches (`q=Earth`, `q=The Bear`) go through Radarr/Sonarr lookup and can be slow or time out. When Sonarr does not answer in time you see `"Sonarr unavailable; search failed"` — this is especially common for short titles like "Earth".

The recommended flow is that the **bot** has its **own** TMDB API key, kept on the bot side, **not** in mediastack. Get a free key (v3 key or API Read Access Token) from [themoviedb.org/settings/api](https://www.themoviedb.org/settings/api). mediastack itself needs no TMDB key for this.

1. Search TMDB: `/3/search/movie`, `/3/search/tv`, or `/3/search/multi`.
2. Show posters from `https://image.tmdb.org/t/p/w500/<poster_path>`.
3. For a show, resolve TVDB: `GET /3/tv/{id}/external_ids` → `tvdb_id`.
4. Call mediastack search with `tmdb:<id>` or `tvdb:<id>` to check `inLibrary`.
5. Request by that id (`POST /api/v1/request` with `tmdbId` or `tvdbId`).

Id lookups skip the slow catalogue search, so they stay fast even when a name search would time out.

### Alert webhook (optional)

The monitor can push its alerts to the bot as well as Telegram. Set both in `.env`:

| Variable | Description |
|----------|-------------|
| `ALERT_WEBHOOK_URL` | Endpoint the monitor POSTs alerts to, e.g. `https://<your-bot-host>/alerts` |
| `ALERT_WEBHOOK_SECRET` | Shared secret sent as `Authorization: Bearer <ALERT_WEBHOOK_SECRET>`. Never commit. Generate with `openssl rand -hex 32` |

Then `docker compose up -d --force-recreate monitor`. Each alert is sent as:

```
POST $ALERT_WEBHOOK_URL
Authorization: Bearer <ALERT_WEBHOOK_SECRET>
Content-Type: application/json

{"text": "✅ Download complete\n\n🎬 <name>\n💾 <size>\n\nAvailable on Plex now.", "source": "mediastack"}
```

`text` is the Telegram message with HTML tags stripped. Sent for download started, 10-minute still-downloading, download complete, fake release blocked, and service down / back online; **not** for the 5% "ready to stream" update. If either variable is empty nothing is sent. Webhook errors (5 s timeout) are logged and never affect Telegram.

### Tests

```bash
python3 -m unittest discover -s monitor -v
```

## Troubleshooting

### Synology-Specific Issues

| Problem | Cause | Fix |
|---------|-------|-----|
| `error gathering device information... /dev/net/tun: no such file or directory` | TUN device missing (happens after reboot if boot script not set up) | `mkdir -p /dev/net && mknod /dev/net/tun c 10 200 && chmod 600 /dev/net/tun` |
| `Could not create required directory '/config/.cache/qBittorrent'` | Permissions mismatch | `chown -R <PUID>:<PGID> /volume2/docker/mediastack/config && chmod -R 755 /volume2/docker/mediastack/config` |
| `docker: command not found` | Docker not in PATH on Synology | Use full path: `/usr/local/bin/docker` |
| `sudo: a terminal is required to read the password` | Can't use sudo non-interactively | SSH as root instead, or use `ssh -t` for interactive sudo |
| qBittorrent WebUI unreachable from host | Port mapped but CSRF blocking | Access via `http://<nas-ip>:8080`, ensure `FIREWALL_INPUT_PORTS=8080` in Gluetun |
| False "service down" alerts from monitor | Health check getting HTTP 403 from qBittorrent CSRF protection | Fixed in monitor.py — any HTTP response (including 403) = service is up |
| qBittorrent gone after NAS reboot | Docker restart policy ignores `depends_on`; qbittorrent starts before gluetun is healthy and dies | Handled by `mediastack-boot.service` (installed by setup.sh) — re-runs `compose up -d` at boot |
| Telegram commands randomly ignored / adds don't download | A second bot process polling the same token (409 `Conflict` in logs) steals updates | Only monitor may use the token — `docker rm -f` any other bot container (e.g. old searcharr) |
| Bot API returns 503 | `BOT_API_TOKEN` not in the monitor container env | Add it to `.env` (or re-run `setup.sh`) then `docker compose up -d --force-recreate monitor` |
| Bot API returns 401 | Missing/wrong `Authorization: Bearer` header | Use the value of `BOT_API_TOKEN` from `.env`; never commit it |
| Cloud Grok cannot reach the API | Cloud assistants aren't on the tailnet | Use the Funnel URL `https://<your-host>.ts.net` (`ts-mediabot` proxies only to monitor:8787; Bearer token required). If the node won't register, `TS_AUTHKEY` in `.env` is expired/revoked — generate a new one |
| `"Sonarr unavailable; search failed"` on short titles | Radarr/Sonarr name lookup timed out | Search TMDB on the bot side, then call mediastack with `tmdb:` / `tvdb:` — see [Separate TMDB setup](#separate-tmdb-setup-for-the-bot-recommended) |

### General Issues

| Problem | Fix |
|---------|-----|
| VPN not connecting | `docker compose logs gluetun` — check WireGuard key, server country |
| Radarr can't reach qBittorrent | Download client host must be `gluetun`, not `localhost` or `qbittorrent` |
| Plex not showing movie | Trigger library scan: Settings → Manage → Libraries → Scan Library Files. File may still be downloading. |
| Permissions errors | PUID/PGID must match across all containers. On Synology, typically `1026:100`. |
| Telegram bot not responding | Check `docker compose logs monitor` — look for 409 `Conflict` (second poller on the token) or stale API key, fix with `--force-recreate` |
| Bot API not listening | `docker compose logs monitor` should show `Bot API listening on 0.0.0.0:8787`. Rebuild monitor after pulling `api.py` / `media.py`. |

## Common Commands

```bash
# On Synology, prefix with /usr/local/bin/ or set PATH
export PATH="/usr/local/bin:$PATH"

docker compose up -d              # Start all
docker compose down               # Stop all
docker compose logs <service> -f  # View logs (gluetun, radarr, monitor, etc.)
docker compose up -d --build      # Rebuild after code changes (monitor)
docker compose up -d --force-recreate monitor  # Fix stale env vars
./setup.sh                        # Re-run setup (idempotent)

# Verify VPN
docker exec gluetun wget -qO- https://api.ipify.org
docker exec qbittorrent curl -sf https://api.ipify.org

# Update all images manually
docker compose pull && docker compose up -d
```

## AI Assistant Notes

When helping deploy or debug this stack:

1. **SSH access**: Root SSH is required for Docker on Synology. User SSH key must be copied to `/root/.ssh/authorized_keys`. Docker binary is at `/usr/local/bin/docker`.

2. **File transfer**: Synology may not have `scp`/`sftp` subsystem enabled. Use `cat file | ssh root@nas "cat > /path/file"` instead.

3. **No git on Synology**: Copy files individually via SSH pipe. For updates, only copy changed files then `docker compose up -d --build`.

4. **TUN device**: Must exist at `/dev/net/tun` before Gluetun starts. Create it and install the boot script at `/usr/local/etc/rc.d/tun.sh`.

5. **Permissions**: Synology default user is typically `uid=1026 gid=100`. All config and media dirs must be owned by this user. Run `chown -R 1026:100` and `chmod -R 755` on config dirs after creation.

6. **PATH**: Docker commands need `/usr/local/bin/` prefix on Synology. When running setup.sh, use `PATH="/usr/local/bin:$PATH" bash setup.sh`.

7. **Volume paths**: The compose file has dual paths (local `./` and Synology `/volume*/`). Use `sed` to switch: comment out `./` lines, uncomment `/volume*/` lines, replacing `volume1` with the correct volume number.

8. **One bot per token**: Telegram allows a single `getUpdates` poller per bot token. Monitor owns the token; never run a second bot container (searcharr was retired for this). Symptom of a duplicate: 409 `Conflict` in logs, commands randomly ignored, shows added but never searched. The HTTP/MCP API on :8787 is a separate process in the same monitor container — it does not poll Telegram.

9. **Health check false positives**: qBittorrent returns HTTP 403 for unauthenticated API requests due to CSRF protection. The monitor treats any HTTP response (including 403) as "service is up" — only connection failures trigger alerts.

10. **Deploy flow**: `copy files → docker compose up -d --build → setup.sh`. The setup script is idempotent and skips already-configured services. Copy `monitor/media.py`, `monitor/api.py` and `monitor/start.py` as well as `bot.py`.

11. **Bot API**: Authenticated HTTP on port 8787 (`BOT_API_TOKEN`). Same Radarr/Sonarr add path as Telegram. Do not WAN-forward 8787; cloud assistants use the `ts-mediabot` Funnel sidecar (`https://<your-host>.ts.net`). See [Bot integration](#bot-integration).
