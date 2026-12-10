#!/usr/bin/env python3
"""
Download monitor — polls qBittorrent, sends Telegram notifications.
Milestones: download started, 5% (ready to stream), 10 min still going, complete.
"""

import os, re, html, time, json, urllib.request, urllib.parse, logging

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger("monitor")

QB_URL = os.environ.get("QB_URL", "http://gluetun:8080")
QB_USER = os.environ.get("QB_USER", "admin")
QB_PASS = os.environ.get("QB_PASS", "mediastack2026")
BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
POLL_INTERVAL = int(os.environ.get("POLL_INTERVAL", "15"))
# Human-facing links use each service's tailnet node (ts-* sidecars), same as bot.py.
TAILSCALE_HOST = os.environ.get("TAILSCALE_HOST", "synas.taileb2294.ts.net")
TAILNET = TAILSCALE_HOST.split(".", 1)[1] if "." in TAILSCALE_HOST else TAILSCALE_HOST
PLEX_URL = os.environ.get("PLEX_URL", "http://plex:32400")
PLEX_TOKEN = os.environ.get("PLEX_TOKEN", "")
# Optional: mirror alerts to a webhook (both must be set)
ALERT_WEBHOOK_URL = os.environ.get("ALERT_WEBHOOK_URL", "")
ALERT_WEBHOOK_SECRET = os.environ.get("ALERT_WEBHOOK_SECRET", "")

# Track per torrent: milestones sent + first-seen timestamp
torrents_state = {}  # hash -> {"milestones": set(), "first_seen": float}


def send_telegram(text, webhook=True):
    if BOT_TOKEN and CHAT_ID:
        data = json.dumps({"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML"}).encode()
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            data=data, headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=10)
        except Exception as e:
            log.error(f"Telegram send failed: {e}")
    if webhook:
        send_webhook(text)


def send_webhook(text):
    """POST the alert as plain text to ALERT_WEBHOOK_URL. Never raises."""
    if not ALERT_WEBHOOK_URL or not ALERT_WEBHOOK_SECRET:
        return
    try:
        plain = html.unescape(re.sub(r"<[^>]+>", "", text))
        req = urllib.request.Request(
            ALERT_WEBHOOK_URL,
            data=json.dumps({"text": plain, "source": "mediastack"}).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {ALERT_WEBHOOK_SECRET}"})
        urllib.request.urlopen(req, timeout=5)
    except Exception as e:
        log.error(f"Alert webhook failed: {e}")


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
_qb_ready = False


def _qb_request(path):
    """GET a qBittorrent API path, attaching the session cookie if we hold one."""
    req = urllib.request.Request(f"{QB_URL}/api/v2/{path}")
    if _qb_cookie:
        req.add_header("Cookie", _qb_cookie)
    return urllib.request.urlopen(req, timeout=10)


def qb_login():
    """Connect to qBittorrent, with or without a session.

    qBittorrent bypasses auth for our subnets (see README → Authentication), and
    a bypassed login returns no Set-Cookie — there is no session to hold. So the
    cookie is optional: what settles it is whether a real API call answers.
    """
    global _qb_cookie, _qb_ready
    _qb_cookie = None
    data = urllib.parse.urlencode({"username": QB_USER, "password": QB_PASS}).encode()
    req = urllib.request.Request(f"{QB_URL}/api/v2/auth/login", data=data)
    try:
        resp = urllib.request.urlopen(req, timeout=10)
        resp.read()
        for cookie in resp.headers.get_all("Set-Cookie") or []:
            if "SID=" in cookie:
                _qb_cookie = cookie.split(";")[0]
                break
    except Exception as e:
        log.error(f"qBittorrent login failed: {e}")
    try:
        _qb_ready = bool(_qb_request("app/version").read())
    except Exception as e:
        log.error(f"qBittorrent not reachable: {e}")
        _qb_ready = False
    return _qb_ready


def qb_torrents():
    global _qb_cookie, _qb_ready
    if not _qb_ready:
        if not qb_login():
            return []
    try:
        return json.loads(_qb_request("torrents/info").read())
    except Exception:
        _qb_cookie = None
        _qb_ready = False
        return []


# ── Fake-release guard ──────────────────────────────────────────────────────
# Public indexers serve ~1 GB Windows executables named like real episodes and
# movies. Nothing here runs Windows, so any torrent carrying one is a fake: drop
# it as soon as its file list is known, via the owning *arr (blocklist + search
# again) so the fake never downloads and never triggers "Download complete".

BLOCKED_EXTENSIONS = (".exe", ".msi", ".scr", ".bat", ".cmd", ".lnk")
ARR = {
    "radarr": (os.environ.get("RADARR_URL", "http://radarr:7878"), os.environ.get("RADARR_API_KEY", "")),
    "sonarr": (os.environ.get("SONARR_URL", "http://sonarr:8989"), os.environ.get("SONARR_API_KEY", "")),
}


def _qb_post(path, fields):
    req = urllib.request.Request(f"{QB_URL}/api/v2/{path}", data=urllib.parse.urlencode(fields).encode())
    if _qb_cookie:
        req.add_header("Cookie", _qb_cookie)
    return urllib.request.urlopen(req, timeout=10)


def blocked_files(h):
    """Names of blocked files in torrent h; None while metadata is still loading."""
    files = json.loads(_qb_request(f"torrents/files?hash={h}").read())
    if not files:
        return None
    return [f["name"] for f in files if f["name"].lower().endswith(BLOCKED_EXTENSIONS)]


def arr_remove(arr, h):
    """Remove + blocklist the queue item for torrent h; Arr then searches again. False if not queued (yet)."""
    url, key = ARR[arr]
    req = urllib.request.Request(f"{url}/api/v3/queue?pageSize=1000", headers={"X-Api-Key": key})
    for r in json.loads(urllib.request.urlopen(req, timeout=15).read())["records"]:
        if r.get("downloadId", "").lower() == h:
            req = urllib.request.Request(
                f"{url}/api/v3/queue/{r['id']}?removeFromClient=true&blocklist=true",
                method="DELETE", headers={"X-Api-Key": key})
            urllib.request.urlopen(req, timeout=15)
            return True
    return False


def reject_fake(t, bad, first_seen, now):
    """Drop a fake torrent. Returns False to retry on the next poll."""
    h, cat = t["hash"], (t.get("category") or "").lower()
    arr = next((a for a in ARR if a in cat), None)
    if arr and arr_remove(arr, h):
        how = f"blocklisted in {arr.capitalize()}, searching for another release"
    elif arr and now - first_seen < 300:
        return False  # the *arr hasn't picked the download up into its queue yet
    else:
        _qb_post("torrents/delete", {"hashes": h, "deleteFiles": "true"})
        how = "deleted from qBittorrent"
    send_telegram(
        f"🚫 <b>Blocked fake release</b>\n\n"
        f"🎬 {t['name']}\n"
        f"Contains {', '.join(bad)} — {how}.")
    log.warning(f"Blocked fake ({', '.join(bad)}): {t['name']} — {how}")
    return True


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

        # Hold all notifications until the file list has been vetted
        if "vetted" not in ms:
            try:
                bad = blocked_files(h)
                if bad is None:
                    continue
                if bad:
                    if reject_fake(t, bad, first_seen, now):
                        ms.update({"vetted", "rejected"})
                    continue
                ms.add("vetted")
            except Exception as e:
                log.error(f"Fake check failed for {name}: {e}")
                continue
        if "rejected" in ms:
            continue

        # ── Download started
        if "start" not in ms and state in ACTIVE_STATES:
            ms.add("start")
            send_telegram(
                f"📥 <b>Download started</b>\n\n"
                f"🎬 {name}\n"
                f"💾 {size}\n\n"
                f"You can start watching on Plex once enough has downloaded.\n\n"
                f"<b>Services:</b>\n"
                f"• Plex: https://plex.{TAILNET}/web\n"
                f"• Jellyfin: https://jellyfin.{TAILNET}\n"
                f"• Radarr: https://radarr.{TAILNET}\n"
                f"• Sonarr: https://sonarr.{TAILNET}\n"
                f"• qBittorrent: https://qbittorrent.{TAILNET}\n"
                f"• Prowlarr: https://prowlarr.{TAILNET}")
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
                f"The movie should now be playable on Plex.",
                webhook=False)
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
        if h not in active_hashes and torrents_state[h]["milestones"] & {"done", "rejected"}:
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
