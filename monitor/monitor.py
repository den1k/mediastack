#!/usr/bin/env python3
"""
Download monitor — polls qBittorrent, sends Telegram notifications.
Milestones: download started, 5% (ready to stream), 10 min still going, complete.
"""

import os, time, json, urllib.request, urllib.parse, logging

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger("monitor")

QB_URL = os.environ.get("QB_URL", "http://gluetun:8080")
QB_USER = os.environ.get("QB_USER", "admin")
QB_PASS = os.environ.get("QB_PASS", "mediastack2026")
BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
POLL_INTERVAL = int(os.environ.get("POLL_INTERVAL", "15"))
LOCAL_IP = os.environ.get("LOCAL_IP", "localhost")
PLEX_URL = os.environ.get("PLEX_URL", "http://plex:32400")
PLEX_TOKEN = os.environ.get("PLEX_TOKEN", "")

# Track per torrent: milestones sent + first-seen timestamp
torrents_state = {}  # hash -> {"milestones": set(), "first_seen": float}


def send_telegram(text):
    if not BOT_TOKEN or not CHAT_ID:
        return
    data = json.dumps({"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML"}).encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
        data=data, headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=10)
    except Exception as e:
        log.error(f"Telegram send failed: {e}")


def plex_scan():
    """Trigger a Plex library scan (refreshes all sections)."""
    if not PLEX_TOKEN:
        return
    try:
        params = urllib.parse.urlencode({"X-Plex-Token": PLEX_TOKEN})
        url = f"{PLEX_URL}/library/sections/all/refresh?{params}"
        urllib.request.urlopen(url, timeout=10)
        log.info("Plex library scan triggered")
    except Exception as e:
        log.error(f"Plex scan failed: {e}")


def format_size(b):
    if b <= 0:
        return "unknown"
    for unit in ["B", "KB", "MB", "GB"]:
        if abs(b) < 1024:
            return f"{b:.1f} {unit}"
        b /= 1024
    return f"{b:.1f} TB"


def format_speed(bps):
    return f"{format_size(bps)}/s"


def format_eta(seconds):
    if seconds <= 0 or seconds > 8640000:
        return "unknown"
    h, r = divmod(seconds, 3600)
    m, s = divmod(r, 60)
    return f"{int(h)}h {int(m)}m" if h > 0 else f"{int(m)}m {int(s)}s"


def progress_bar(pct):
    fill = int(pct / 5)
    return "█" * fill + "░" * (20 - fill)


# ── qBittorrent ──────────────────────────────────────────────────────────────

_qb_cookie = None


def qb_login():
    global _qb_cookie
    data = urllib.parse.urlencode({"username": QB_USER, "password": QB_PASS}).encode()
    req = urllib.request.Request(f"{QB_URL}/api/v2/auth/login", data=data)
    try:
        resp = urllib.request.urlopen(req, timeout=10)
        for cookie in resp.headers.get_all("Set-Cookie") or []:
            if "SID=" in cookie:
                _qb_cookie = cookie.split(";")[0]
                return True
    except Exception as e:
        log.error(f"qBittorrent login failed: {e}")
    return False


def qb_torrents():
    global _qb_cookie
    if not _qb_cookie:
        if not qb_login():
            return []
    req = urllib.request.Request(f"{QB_URL}/api/v2/torrents/info")
    req.add_header("Cookie", _qb_cookie)
    try:
        resp = urllib.request.urlopen(req, timeout=10)
        return json.loads(resp.read())
    except Exception:
        _qb_cookie = None
        return []


# ── Milestone Checker ────────────────────────────────────────────────────────

ACTIVE_STATES = ("downloading", "stalledDL", "metaDL", "forcedDL", "queuedDL")


def check_milestones():
    torrents = qb_torrents()
    now = time.time()

    for t in torrents:
        h = t["hash"]
        pct = t["progress"] * 100
        name = t["name"]
        state = t["state"]
        size = format_size(t.get("total_size", 0))
        speed = format_speed(t.get("dlspeed", 0))
        eta = format_eta(t.get("eta", 0))

        if h not in torrents_state:
            torrents_state[h] = {"milestones": set(), "first_seen": now}

        ms = torrents_state[h]["milestones"]
        first_seen = torrents_state[h]["first_seen"]

        # ── Download started
        if "start" not in ms and state in ACTIVE_STATES:
            ms.add("start")
            send_telegram(
                f"📥 <b>Download started</b>\n\n"
                f"🎬 {name}\n"
                f"💾 {size}\n\n"
                f"You can start watching on Plex once enough has downloaded.\n\n"
                f"<b>Services:</b>\n"
                f"• Plex: http://{LOCAL_IP}:32400/web\n"
                f"• Radarr: http://{LOCAL_IP}:7878\n"
                f"• Sonarr: http://{LOCAL_IP}:8989\n"
                f"• qBittorrent: http://{LOCAL_IP}:8080\n"
                f"• Prowlarr: http://{LOCAL_IP}:9696")
            log.info(f"Notified: started — {name}")
            plex_scan()

        # ── 5% — ready to stream
        if "5pct" not in ms and pct >= 5 and state in ("downloading", "forcedDL"):
            ms.add("5pct")
            send_telegram(
                f"▶️ <b>Ready to stream</b>\n\n"
                f"🎬 {name}\n"
                f"{progress_bar(pct)} {pct:.0f}%\n"
                f"⬇️ {speed} · ⏱ {eta}\n\n"
                f"The movie should now be playable on Plex.")
            log.info(f"Notified: 5% — {name}")
            plex_scan()

        # ── 10 min still downloading
        if "10min" not in ms and (now - first_seen) >= 600 and pct < 100 and state in ACTIVE_STATES:
            ms.add("10min")
            send_telegram(
                f"⏳ <b>Still downloading</b> (10 min)\n\n"
                f"🎬 {name}\n"
                f"{progress_bar(pct)} {pct:.0f}%\n"
                f"⬇️ {speed} · ⏱ {eta} · 💾 {size}")
            log.info(f"Notified: 10min — {name}")

        # ── Complete
        if "done" not in ms and pct >= 100:
            ms.add("done")
            send_telegram(
                f"✅ <b>Download complete</b>\n\n"
                f"🎬 {name}\n"
                f"💾 {size}\n\n"
                f"Available on Plex now.")
            log.info(f"Notified: complete — {name}")
            plex_scan()

    # Clean up finished torrents
    active_hashes = {t["hash"] for t in torrents}
    for h in list(torrents_state.keys()):
        if h not in active_hashes and "done" in torrents_state[h]["milestones"]:
            del torrents_state[h]


# ── Health Checker ───────────────────────────────────────────────────────────

RADARR_URL = os.environ.get("RADARR_URL", "http://radarr:7878")
RADARR_KEY = os.environ.get("RADARR_API_KEY", "")
PROWLARR_URL = os.environ.get("PROWLARR_URL", "http://prowlarr:9696")
HEALTH_INTERVAL = 120  # check every 2 minutes

# Track which services are currently down (to avoid spamming)
services_down = {}  # name -> first_down_time
services_notified = set()  # services we've already notified about


def check_url(url, timeout=10):
    try:
        req = urllib.request.Request(url)
        urllib.request.urlopen(req, timeout=timeout)
        return True
    except urllib.error.HTTPError:
        # Any HTTP response (even 403) means the service is up
        return True
    except Exception:
        return False


def check_health():
    now = time.time()
    checks = {
        "Gluetun/qBittorrent": f"{QB_URL}/api/v2/app/version",
        "Radarr": f"{RADARR_URL}/ping",
        "Plex": f"{PLEX_URL}/identity",
        "Prowlarr": f"{PROWLARR_URL}/ping",
    }

    for name, url in checks.items():
        up = check_url(url)

        if up:
            # Service recovered
            if name in services_notified:
                send_telegram(f"✅ <b>{name} is back online</b>")
                log.info(f"Health: {name} recovered")
                services_notified.discard(name)
            services_down.pop(name, None)
        else:
            # Service is down
            if name not in services_down:
                services_down[name] = now

            down_seconds = now - services_down[name]

            # Notify after 30 seconds of downtime (avoids transient restarts)
            if name not in services_notified and down_seconds >= 30:
                services_notified.add(name)
                send_telegram(
                    f"🔴 <b>{name} is down!</b>\n\n"
                    f"Service has been unreachable for {int(down_seconds)}s.\n"
                    f"Check logs: <code>docker compose logs {name.lower().split('/')[0]}</code>")
                log.warning(f"Health: {name} is DOWN")


# ── Startup Seeding ─────────────────────────────────────────────────────────

def seed_existing_torrents():
    """Pre-populate state from qBittorrent so existing torrents don't re-notify."""
    torrents = qb_torrents()
    now = time.time()
    for t in torrents:
        h = t["hash"]
        pct = t["progress"] * 100
        state = t["state"]
        ms = set()
        if state in ACTIVE_STATES or pct > 0:
            ms.add("start")
        if pct >= 5:
            ms.add("5pct")
        if pct >= 100:
            ms.add("done")
        ms.add("10min")
        torrents_state[h] = {"milestones": ms, "first_seen": now}
    log.info(f"Seeded state for {len(torrents)} existing torrents (notifications suppressed)")


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    log.info("Download monitor starting...")

    # Wait for qBittorrent
    for _ in range(60):
        if qb_login():
            log.info("Connected to qBittorrent")
            break
        time.sleep(5)
    else:
        log.error("Could not connect to qBittorrent")

    seed_existing_torrents()

    log.info(f"Polling every {POLL_INTERVAL}s, health checks every {HEALTH_INTERVAL}s")

    last_health_check = 0

    while True:
        try:
            check_milestones()

            now = time.time()
            if now - last_health_check >= HEALTH_INTERVAL:
                check_health()
                last_health_check = now
        except Exception as e:
            log.error(f"Monitor error: {e}")
        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()
