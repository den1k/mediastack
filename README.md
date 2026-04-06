# Synology Media Stack

Text a movie title on Telegram → auto-download via VPN → stream on Jellyfin.

## How It Works

```
You (Telegram)
  │
  ├─→ /movie Interstellar
  │     └─→ Bot searches Radarr → shows results → you pick one
  │
  ├─→ Radarr finds torrents via Prowlarr indexers
  │     └─→ Sends to qBittorrent (routed through VPN)
  │
  ├─→ Bot notifies you:
  │     📥 "Download started"
  │     ▶️ "Ready to stream" (at 5%)
  │     ✅ "Download complete"
  │
  └─→ Watch on Jellyfin (even while downloading)
```

## Services

| Service | What it does | Port |
|---------|-------------|------|
| **Gluetun** | VPN gateway with kill-switch. Only qBittorrent routes through it. Uses WireGuard (Surfshark). | — |
| **qBittorrent** | Torrent download client. Sequential download enabled so you can stream while downloading. | 8080 |
| **Radarr** | Movie manager. Monitors wanted movies, searches indexers every 6 hours, sends downloads to qBittorrent, organizes completed files. | 7878 |
| **Prowlarr** | Indexer manager. Provides torrent search across multiple sites (Knaben, YTS, TPB, TorrentGalaxy, LimeTorrents). Auto-syncs to Radarr. | 9696 |
| **Jellyfin** | Media server for streaming. Shows both completed movies and in-progress downloads. Direct play preferred. | 8096 |
| **Bot** | Custom Telegram bot. Search/add movies (`/movie`), check downloads (`/downloads`), auto-notifications at 0%/5%/100%. | — |

## Setup

### Prerequisites
- Docker + Docker Compose
- A Surfshark VPN account with WireGuard keys
- A Telegram bot token (from [@BotFather](https://t.me/BotFather))
- Your Telegram chat ID (send `/start` to [@userinfobot](https://t.me/userinfobot))

### Quick Start

```bash
cp .env.example .env
# Edit .env with your values (VPN keys, Telegram token, chat ID)

docker compose up -d
./setup.sh
```

That's it. The setup script configures everything automatically:
- qBittorrent password, download paths, sequential download
- Radarr root folder, download client, quality profile (HD-1080p, prefer 5.1/Atmos), Telegram notifications
- Prowlarr → Radarr connection + 5 public torrent indexers
- Jellyfin setup wizard, admin user, Movies library (completed + in-progress)
- Telegram bot commands, startup notification
- VPN verification

### .env Variables

| Variable | Description |
|----------|-------------|
| `PUID` / `PGID` | User/group ID for file permissions |
| `TZ` | Timezone (e.g. `America/New_York`) |
| `VPN_SERVICE_PROVIDER` | VPN provider (`surfshark`) |
| `VPN_TYPE` | `wireguard` (preferred) or `openvpn` |
| `WIREGUARD_PRIVATE_KEY` | From Surfshark manual setup |
| `WIREGUARD_ADDRESSES` | From Surfshark .conf file (e.g. `10.14.0.2/16`) |
| `SERVER_COUNTRIES` | VPN server country (e.g. `Netherlands`) |
| `MEDIA_USER` / `MEDIA_PASS` | Shared login for all web UIs |
| `TELEGRAM_BOT_TOKEN` | From @BotFather |
| `TELEGRAM_CHAT_ID` | Your numeric chat ID |
| `RADARR_API_KEY` | Auto-filled by setup.sh |
| `LAN_SUBNET` | Your local network (e.g. `192.168.1.0/24`) |

## Usage

### Telegram Bot Commands

| Command | Description |
|---------|-------------|
| `/movie <title>` | Search and add a movie |
| `/downloads` | Show active downloads with progress bars |
| `/help` | Show available commands |
| Any text | Treated as a movie search |

### Download Notifications

The bot automatically sends Telegram messages:
- **📥 Download started** — with file size
- **▶️ Ready to stream** — at 5% (enough for sequential playback on Jellyfin)
- **✅ Download complete** — movie is fully available

### Quality Profile

Movies are downloaded as **1080p** with a preference for good audio:
- Allowed: WEBDL-1080p, WEBRip-1080p, Bluray-1080p, Remux-1080p
- Cutoff: Bluray-1080p (upgrades allowed)
- Custom format: +100 score for 5.1, 7.1, DTS-HD MA, TrueHD, Dolby Atmos
- Sequential download + first/last piece priority (stream while downloading)

### Web UIs

All services share the same login (set via `MEDIA_USER` / `MEDIA_PASS` in `.env`):

| Service | URL |
|---------|-----|
| Radarr | `http://<host>:7878` |
| qBittorrent | `http://<host>:8080` |
| Prowlarr | `http://<host>:9696` |
| Jellyfin | `http://<host>:8096` |

## Synology DS220+ Deployment

### Create Folders

```bash
mkdir -p /volume1/docker/mediastack/config/{gluetun,qbittorrent,radarr,prowlarr,jellyfin/cache}
mkdir -p /volume1/media/{movies,downloads}
chown -R 1026:100 /volume1/docker/mediastack/ /volume1/media/
```

### Update Volume Paths

In `docker-compose.yml`, comment out the `./` paths and uncomment the `/volume1/...` paths.

### Import into Container Manager

1. Upload files to `/volume1/docker/mediastack/`
2. Container Manager → Project → Create → path: `/volume1/docker/mediastack`
3. Run `./setup.sh` via SSH

### Hardware Transcoding

The DS220+ has Intel Quick Sync. Uncomment in `docker-compose.yml`:
```yaml
devices:
  - /dev/dri:/dev/dri
```
Then enable VAAPI or QSV in Jellyfin → Dashboard → Playback → Transcoding.

## Network Design

- **Only qBittorrent** routes through Gluetun VPN (`network_mode: service:gluetun`)
- All other services run on the normal Docker bridge network (`mediastack`)
- Gluetun firewall allows qBittorrent WebUI (port 8080) and torrent traffic (port 6881) from LAN
- `FIREWALL_OUTBOUND_SUBNETS` allows Radarr to reach qBittorrent through Gluetun

## Idempotent Setup

`setup.sh` is safe to run multiple times. It skips already-configured steps:
```
[✓] Radarr → root folder already configured (skipped)
[✓] Radarr → download client already configured (skipped)
[✓] Prowlarr → 5 indexers already configured (skipped)
[✓] Jellyfin → already set up (skipped)
```

## Common Commands

```bash
docker compose up -d              # Start
docker compose down               # Stop
docker compose logs bot -f        # Bot logs
docker compose logs gluetun -f    # VPN logs
docker compose up -d --build bot  # Rebuild bot after code changes
./setup.sh                        # Re-run setup (idempotent)

# Verify VPN
docker exec gluetun wget -qO- https://api.ipify.org
docker exec qbittorrent curl -sf https://api.ipify.org

# Update all images
docker compose pull && docker compose up -d
```

## DS220+ Tips

- **RAM**: Upgrade to 6 GB. Stock 2 GB is tight for this stack.
- **Permissions**: #1 cause of issues. Verify PUID/PGID match across all containers.
- **Radarr download client host**: Use `gluetun`, not `localhost` or `qbittorrent`.
- **VPN not connecting**: Check `docker compose logs gluetun` for auth errors.
- **qBittorrent unreachable**: Ensure `FIREWALL_INPUT_PORTS=8080` is set in Gluetun.
