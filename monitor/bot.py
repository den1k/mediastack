#!/usr/bin/env python3
"""
Media Stack Telegram Bot
- /movie <title> — search and add movies to Radarr
- /downloads — show active downloads
- Auto-notifications at download start, 5%, and completion
"""

import os, time, json, urllib.request, logging

from media import (
    api_request,
    radarr_get,
    sonarr_get,
    search_shows,
    add_show,
    monitor_season,
    get_season_info,
    search_movies,
    add_movie,
    qb_login,
    qb_torrents,
    format_size,
    format_speed,
    format_eta,
    get_poster_url,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger("bot")

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
ALLOWED_USERS = set(filter(None, os.environ.get("TELEGRAM_CHAT_ID", "").split(",")))
RADARR_KEY = os.environ.get("RADARR_API_KEY", "")
SONARR_KEY = os.environ.get("SONARR_API_KEY", "")

# Human-facing URLs. The *_URL values above are in-network addresses (docker
# DNS, gluetun's netns) and are useless to a phone; these are the tailnet
# addresses, which is how the stack is reached from anywhere. No login on any
# of them — see README → Authentication.
TAILSCALE_HOST = os.environ.get("TAILSCALE_HOST", "synas.taileb2294.ts.net")

# Every service has its own tailnet node (the ts-* sidecars), so each answers on
# https://<node>.<tailnet> with no port. Derive the tailnet from the NAS's own
# name so there is still just the one thing to change if it's ever renamed.
TAILNET = TAILSCALE_HOST.split(".", 1)[1] if "." in TAILSCALE_HOST else TAILSCALE_HOST

SERVICES = [
    ("Plex", "plex", "/web"),
    ("Jellyfin", "jellyfin", ""),
    ("qBittorrent", "qbittorrent", ""),
    ("Radarr", "radarr", ""),
    ("Sonarr", "sonarr", ""),
    ("Prowlarr", "prowlarr", ""),
]


def service_url(node, path=""):
    return f"https://{node}.{TAILNET}{path}"


QB_WEBUI_URL = os.environ.get("QB_WEBUI_URL") or service_url("qbittorrent")

# State
pending_searches = {}  # chat_id -> list of search results
pending_show_searches = {}  # chat_id -> list of show search results
pending_season_picks = {}   # chat_id -> {"series_id": int, "title": str}
bot_offset = 0


# ── Telegram helpers ─────────────────────────────────────────────────────────

def tg_send(chat_id, text, reply_markup=None):
    """Send a Telegram message."""
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    api_request(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage", payload)


def tg_send_photo(chat_id, photo_url, caption="", reply_markup=None):
    """Send a photo with caption."""
    payload = {"chat_id": chat_id, "photo": photo_url, "caption": caption, "parse_mode": "HTML"}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return api_request(f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto", payload)


def tg_answer_callback(callback_id, text=""):
    """Answer a callback query."""
    api_request(f"https://api.telegram.org/bot{BOT_TOKEN}/answerCallbackQuery",
                {"callback_query_id": callback_id, "text": text})


def tg_edit_message(chat_id, message_id, text):
    """Edit a message."""
    api_request(f"https://api.telegram.org/bot{BOT_TOKEN}/editMessageText",
                {"chat_id": chat_id, "message_id": message_id, "text": text, "parse_mode": "HTML"})


def tg_edit_media(chat_id, message_id, photo_url, caption="", reply_markup=None):
    """Edit a photo message's media and caption."""
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "media": {"type": "photo", "media": photo_url, "caption": caption, "parse_mode": "HTML"},
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return api_request(f"https://api.telegram.org/bot{BOT_TOKEN}/editMessageMedia", payload)


def tg_edit_caption(chat_id, message_id, caption, reply_markup=None):
    """Edit a photo message's caption."""
    payload = {"chat_id": chat_id, "message_id": message_id, "caption": caption, "parse_mode": "HTML"}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return api_request(f"https://api.telegram.org/bot{BOT_TOKEN}/editMessageCaption", payload)


def tg_finalize(chat_id, msg_id, text):
    """Update a message (photo or text) to show final status."""
    if tg_edit_caption(chat_id, msg_id, text) is None:
        tg_edit_message(chat_id, msg_id, text)


# ── Bot Command Handlers ────────────────────────────────────────────────────

def help_text():
    """The /start and /help message. Kept separate so it can be rendered without
    sending it (docker exec ... python3 -c 'import bot; print(bot.help_text())')."""
    services = "\n".join(f"{name}: {service_url(node, path)}" for name, node, path in SERVICES)
    return (
        "🎬 <b>Media Stack Bot</b>\n\n"
        "<b>Commands</b>\n"
        "/movie &lt;title&gt; — search and add a movie\n"
        "/show &lt;title&gt; — search and add a TV show\n"
        "/season &lt;title&gt; — download more seasons\n"
        "/downloads — show active downloads\n"
        "/help — show this message\n\n"
        "<b>Services</b> — Tailscale only, no login\n"
        f"{services}"
    )


def handle_start(chat_id):
    tg_send(chat_id, help_text())


def build_movie_carousel(results, index):
    """Build caption and inline keyboard for movie carousel at given index."""
    m = results[index]
    title = m.get("title", "Unknown")
    year = m.get("year", "?")
    overview = m.get("overview", "")
    if len(overview) > 300:
        overview = overview[:297] + "..."
    caption = f"🎬 <b>{title}</b> ({year})\n\n{overview}\n\n📄 {index + 1} / {len(results)}"
    nav = []
    if index > 0:
        nav.append({"text": "◀️ Prev", "callback_data": f"mnav:{index - 1}"})
    nav.append({"text": "✅ Add", "callback_data": f"add:{index}"})
    if index < len(results) - 1:
        nav.append({"text": "Next ▶️", "callback_data": f"mnav:{index + 1}"})
    return caption, {"inline_keyboard": [nav, [{"text": "❌ Cancel", "callback_data": "cancel"}]]}


def build_show_carousel(results, index):
    """Build caption and inline keyboard for show carousel at given index."""
    s = results[index]
    title = s.get("title", "Unknown")
    year = s.get("year", "?")
    network = s.get("network", "")
    overview = s.get("overview", "")
    if len(overview) > 300:
        overview = overview[:297] + "..."
    net_line = f"\n📡 {network}" if network else ""
    caption = f"📺 <b>{title}</b> ({year}){net_line}\n\n{overview}\n\n📄 {index + 1} / {len(results)}"
    nav = []
    if index > 0:
        nav.append({"text": "◀️ Prev", "callback_data": f"snav:{index - 1}"})
    nav.append({"text": "✅ Add", "callback_data": f"show:{index}"})
    if index < len(results) - 1:
        nav.append({"text": "Next ▶️", "callback_data": f"snav:{index + 1}"})
    return caption, {"inline_keyboard": [nav, [{"text": "❌ Cancel", "callback_data": "cancel"}]]}


def handle_movie(chat_id, query):
    if not query:
        tg_send(chat_id, "Usage: /movie &lt;title&gt;\n\nExample: /movie Interstellar")
        return

    tg_send(chat_id, f"🔍 Searching for: <b>{query}</b>...")

    results = search_movies(query)
    if not results:
        tg_send(chat_id, "❌ No results found.")
        return

    results = results[:5]
    pending_searches[str(chat_id)] = results

    caption, markup = build_movie_carousel(results, 0)
    poster = get_poster_url(results[0])

    if poster:
        tg_send_photo(chat_id, poster, caption, markup)
    else:
        tg_send(chat_id, caption, markup)


def handle_downloads(chat_id):
    torrents = qb_torrents()
    active = [t for t in torrents if t["state"] in
              ("downloading", "stalledDL", "metaDL", "forcedDL", "queuedDL")]

    if not active:
        tg_send(chat_id, "📭 No active downloads.")
        return

    lines = ["📥 <b>Active Downloads:</b>\n"]
    for t in active:
        pct = t["progress"] * 100
        name = t["name"]
        speed = format_speed(t.get("dlspeed", 0))
        eta = format_eta(t.get("eta", 0))
        size = format_size(t.get("total_size", 0))
        bar_fill = int(pct / 5)
        bar = "█" * bar_fill + "░" * (20 - bar_fill)
        lines.append(f"🎬 <b>{name}</b>")
        lines.append(f"   {bar} {pct:.1f}%")
        lines.append(f"   💾 {size} · ⬇️ {speed} · ⏱ {eta}\n")

    tg_send(chat_id, "\n".join(lines))


def handle_show(chat_id, query):
    if not query:
        tg_send(chat_id, "Usage: /show &lt;title&gt;\n\nExample: /show Breaking Bad")
        return

    tg_send(chat_id, f"🔍 Searching for: <b>{query}</b>...")

    results = search_shows(query)
    if not results:
        tg_send(chat_id, "❌ No results found.")
        return

    results = results[:5]
    pending_show_searches[str(chat_id)] = results

    caption, markup = build_show_carousel(results, 0)
    poster = get_poster_url(results[0])

    if poster:
        tg_send_photo(chat_id, poster, caption, markup)
    else:
        tg_send(chat_id, caption, markup)


def send_season_picker(chat_id, series, is_new=False):
    """Display season selection buttons for a series."""
    title = series.get("title", "Unknown")
    year = series.get("year", "?")
    series_id = series["id"]

    pending_season_picks[str(chat_id)] = {
        "series_id": series_id,
        "title": title,
    }

    seasons = get_season_info(series)
    header = f"📺 <b>{title} ({year})</b> — {len(seasons)} season{'s' if len(seasons) != 1 else ''}\n\n"
    if is_new:
        header += "Select seasons to download:"
    else:
        header += "Select additional seasons to download:"

    buttons = []
    for s in seasons:
        num = s["number"]
        eps = s["total_eps"]
        have = s["have_eps"]
        if s["monitored"] and have > 0:
            label = f"✓ Season {num} ({have}/{eps} eps)"
            buttons.append([{"text": label, "callback_data": f"ssn_noop:{series_id}:{num}"}])
        elif s["monitored"]:
            label = f"⏳ Season {num} ({eps} eps) — searching..."
            buttons.append([{"text": label, "callback_data": f"ssn_noop:{series_id}:{num}"}])
        else:
            label = f"Season {num} ({eps} eps)"
            buttons.append([{"text": label, "callback_data": f"ssn:{series_id}:{num}"}])

    buttons.append([{"text": "✅ Done", "callback_data": f"ssndone:{series_id}"}])

    tg_send(chat_id, header, {"inline_keyboard": buttons})


def handle_season(chat_id, query):
    if not query:
        tg_send(chat_id, "Usage: /season &lt;title&gt;\n\nExample: /season Breaking Bad")
        return

    all_series = sonarr_get("series") or []
    query_lower = query.lower()
    matches = [s for s in all_series if query_lower in s.get("title", "").lower()]

    if not matches:
        tg_send(chat_id, f"❌ No show found in library matching: <b>{query}</b>\n\nUse /show to add a new show first.")
        return

    if len(matches) == 1:
        send_season_picker(chat_id, matches[0], is_new=False)
        return

    pending_show_searches[str(chat_id)] = matches[:5]
    buttons = []
    for i, s in enumerate(matches[:5]):
        title = s.get("title", "Unknown")
        year = s.get("year", "?")
        buttons.append([{"text": f"{title} ({year})", "callback_data": f"seasonpick:{i}"}])
    buttons.append([{"text": "❌ Cancel", "callback_data": "cancel"}])
    tg_send(chat_id, "Multiple matches. Which show?", {"inline_keyboard": buttons})


def handle_callback(callback_query):
    chat_id = str(callback_query["message"]["chat"]["id"])
    msg_id = callback_query["message"]["message_id"]
    data = callback_query.get("data", "")
    cb_id = callback_query["id"]

    if data == "cancel":
        tg_answer_callback(cb_id, "Cancelled")
        tg_finalize(chat_id, msg_id, "❌ Cancelled.")
        pending_searches.pop(chat_id, None)
        pending_show_searches.pop(chat_id, None)
        return

    if data.startswith("mnav:"):
        idx = int(data.split(":")[1])
        results = pending_searches.get(chat_id, [])
        if idx >= len(results):
            tg_answer_callback(cb_id, "Expired, search again")
            return
        tg_answer_callback(cb_id)
        caption, markup = build_movie_carousel(results, idx)
        poster = get_poster_url(results[idx])
        if poster:
            tg_edit_media(chat_id, msg_id, poster, caption, markup)
        else:
            tg_edit_caption(chat_id, msg_id, caption, markup)
        return

    if data.startswith("snav:"):
        idx = int(data.split(":")[1])
        results = pending_show_searches.get(chat_id, [])
        if idx >= len(results):
            tg_answer_callback(cb_id, "Expired, search again")
            return
        tg_answer_callback(cb_id)
        caption, markup = build_show_carousel(results, idx)
        poster = get_poster_url(results[idx])
        if poster:
            tg_edit_media(chat_id, msg_id, poster, caption, markup)
        else:
            tg_edit_caption(chat_id, msg_id, caption, markup)
        return

    if data.startswith("add:"):
        idx = int(data.split(":")[1])
        results = pending_searches.get(chat_id, [])
        if idx >= len(results):
            tg_answer_callback(cb_id, "Expired, search again")
            return

        movie = results[idx]
        tmdb_id = movie.get("tmdbId")
        title = movie.get("title", "Unknown")
        year = movie.get("year", "?")

        tg_answer_callback(cb_id, f"Adding {title}...")
        tg_finalize(chat_id, msg_id, f"⏳ Adding <b>{title} ({year})</b>...")

        ok, msg = add_movie(tmdb_id, title, year)
        emoji = "✅" if ok else "⚠️"
        tg_finalize(chat_id, msg_id, f"{emoji} {msg}")
        pending_searches.pop(chat_id, None)

    if data.startswith("show:"):
        idx = int(data.split(":")[1])
        results = pending_show_searches.get(chat_id, [])
        if idx >= len(results):
            tg_answer_callback(cb_id, "Expired, search again")
            return

        show_data = results[idx]
        tvdb_id = show_data.get("tvdbId")
        title = show_data.get("title", "Unknown")
        year = show_data.get("year", "?")

        tg_answer_callback(cb_id, f"Adding {title}...")
        tg_finalize(chat_id, msg_id, f"⏳ Adding <b>{title} ({year})</b>...")

        result, status = add_show(tvdb_id, show_data)
        pending_show_searches.pop(chat_id, None)

        if result is None:
            tg_finalize(chat_id, msg_id, f"⚠️ {status}")
            return

        if status == "already_exists":
            tg_finalize(chat_id, msg_id, f"📺 <b>{title}</b> is already in your library.")
            send_season_picker(chat_id, result, is_new=False)
            return

        tg_finalize(chat_id, msg_id, f"✅ Added <b>{title} ({year})</b>")
        series_fresh = sonarr_get(f"series/{result['id']}")
        if series_fresh:
            send_season_picker(chat_id, series_fresh, is_new=True)
        return

    if data.startswith("seasonpick:"):
        idx = int(data.split(":")[1])
        results = pending_show_searches.get(chat_id, [])
        if idx >= len(results):
            tg_answer_callback(cb_id, "Expired, search again")
            return
        tg_answer_callback(cb_id)
        tg_edit_message(chat_id, msg_id, "Loading seasons...")
        pending_show_searches.pop(chat_id, None)
        send_season_picker(chat_id, results[idx], is_new=False)
        return

    if data.startswith("ssn:"):
        parts = data.split(":")
        series_id = int(parts[1])
        season_num = int(parts[2])

        tg_answer_callback(cb_id, f"Downloading Season {season_num}...")

        ok = monitor_season(series_id, season_num)
        if not ok:
            tg_answer_callback(cb_id, "Failed to start download")
            return

        series_fresh = sonarr_get(f"series/{series_id}")
        if series_fresh:
            title = series_fresh.get("title", "Unknown")
            tg_edit_message(chat_id, msg_id, f"📺 <b>{title}</b> — updating seasons...")
            send_season_picker(chat_id, series_fresh, is_new=False)
        return

    if data.startswith("ssn_noop:"):
        tg_answer_callback(cb_id, "Already downloading or downloaded")
        return

    if data.startswith("ssndone:"):
        tg_answer_callback(cb_id, "Done!")
        series_id = int(data.split(":")[1])
        info = pending_season_picks.pop(chat_id, {})
        title = info.get("title", "Show")
        tg_edit_message(chat_id, msg_id, f"✅ <b>{title}</b> — season selection complete.")
        return


# ── Main Bot Loop ───────────────────────────────────────────────────────────

def poll_updates():
    """Poll Telegram for bot updates."""
    global bot_offset
    url = (f"https://api.telegram.org/bot{BOT_TOKEN}/getUpdates"
           f"?offset={bot_offset}&timeout=30&allowed_updates=[\"message\",\"callback_query\"]")
    try:
        req = urllib.request.Request(url)
        resp = urllib.request.urlopen(req, timeout=35)
        data = json.loads(resp.read())
        if not data.get("ok"):
            return []
        results = data.get("result", [])
        if results:
            bot_offset = results[-1]["update_id"] + 1
        return results
    except Exception as e:
        if "timed out" not in str(e).lower():
            log.error(f"Poll error: {e}")
        return []


def process_update(update):
    """Route an update to the right handler."""
    if "callback_query" in update:
        handle_callback(update["callback_query"])
        return

    msg = update.get("message", {})
    chat_id = str(msg.get("chat", {}).get("id", ""))
    text = msg.get("text", "").strip()

    if not chat_id or not text:
        return

    # Optional: restrict to allowed users
    if ALLOWED_USERS and chat_id not in ALLOWED_USERS:
        tg_send(chat_id, "⛔ You are not authorized to use this bot.")
        return

    if text.startswith("/start"):
        handle_start(chat_id)
    elif text.startswith("/movie"):
        query = text[6:].strip()
        handle_movie(chat_id, query)
    elif text.startswith("/show"):
        query = text[5:].strip()
        handle_show(chat_id, query)
    elif text.startswith("/season"):
        query = text[7:].strip()
        handle_season(chat_id, query)
    elif text.startswith("/downloads") or text.startswith("/status"):
        handle_downloads(chat_id)
    elif text.startswith("/help"):
        handle_start(chat_id)
    elif text.startswith("/"):
        tg_send(chat_id, "Unknown command. Try /help")
    else:
        # Treat bare text as a movie search
        handle_movie(chat_id, text)


def register_commands():
    """Register bot commands with Telegram."""
    api_request(f"https://api.telegram.org/bot{BOT_TOKEN}/setMyCommands", {
        "commands": [
            {"command": "movie", "description": "Search and add a movie"},
            {"command": "show", "description": "Search and add a TV show"},
            {"command": "season", "description": "Download more seasons for a show"},
            {"command": "downloads", "description": "Show active downloads"},
            {"command": "help", "description": "Show available commands"},
        ]
    })
    # Telegram caps these at 512 and 120 characters; it rejects the whole call
    # if either runs over, so keep the service list terse.
    description = (
        "Media download bot. Search for movies and TV shows to add to your library.\n\n"
        "Services (Tailscale, no login):\n"
        + "\n".join(f"{name}: {service_url(node, path)}" for name, node, path in SERVICES)
    )
    if len(description) > 512:
        log.error(f"Bot description is {len(description)} chars (max 512), skipping")
    else:
        api_request(f"https://api.telegram.org/bot{BOT_TOKEN}/setMyDescription", {
            "description": description
        })
    api_request(f"https://api.telegram.org/bot{BOT_TOKEN}/setMyShortDescription", {
        "short_description": "Search, download, and stream movies & TV shows"
    })
    log.info("Bot commands registered")


def main():
    log.info("Media Stack Bot starting...")

    if not BOT_TOKEN:
        log.error("TELEGRAM_BOT_TOKEN not set!")
        return
    if not RADARR_KEY:
        log.error("RADARR_API_KEY not set — waiting for setup.sh to run...")
        while not os.environ.get("RADARR_API_KEY"):
            time.sleep(10)

    # Wait for Radarr to be reachable
    log.info("Waiting for Radarr...")
    for _ in range(60):
        if radarr_get("system/status"):
            log.info("Radarr connected")
            break
        time.sleep(5)
    else:
        log.error("Could not connect to Radarr")

    # Wait for qBittorrent
    log.info("Waiting for qBittorrent...")
    for _ in range(30):
        if qb_login():
            log.info("qBittorrent connected")
            break
        time.sleep(5)

    # Wait for Sonarr
    if SONARR_KEY:
        log.info("Waiting for Sonarr...")
        for _ in range(30):
            if sonarr_get("system/status"):
                log.info("Sonarr connected")
                break
            time.sleep(5)
        else:
            log.error("Could not connect to Sonarr")

    register_commands()

    # Send startup notification
    if CHAT_ID:
        tg_send(CHAT_ID, (
            "🎬 <b>Media Stack Bot is ready!</b>\n\n"
            "Send a movie title or use /movie to search.\n"
            "Use /show to add a TV show.\n"
            "Use /downloads to check active downloads."
        ))

    # Main bot polling loop
    log.info("Bot polling started")
    while True:
        try:
            updates = poll_updates()
            for update in updates:
                try:
                    process_update(update)
                except Exception as e:
                    log.error(f"Error processing update: {e}")
        except Exception as e:
            log.error(f"Poll loop error: {e}")
            time.sleep(5)


if __name__ == "__main__":
    main()
