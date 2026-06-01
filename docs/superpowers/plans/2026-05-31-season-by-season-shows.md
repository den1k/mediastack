# Season-by-Season Show Downloads Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `/show` and `/season` Telegram bot commands for season-by-season TV show downloads via Sonarr.

**Architecture:** Extend `monitor/bot.py` with Sonarr API helpers and two new command handlers. Add Sonarr env vars to the monitor service in `docker-compose.yml`. The bot adds shows with monitoring disabled, then explicitly monitors and triggers search for user-selected seasons via inline keyboard buttons.

**Tech Stack:** Python 3 (stdlib only — urllib, json), Sonarr v3 API, Telegram Bot API

**Note:** This project has no test framework. Verification is manual via Telegram and Sonarr API. Each task includes specific manual verification steps.

---

### Task 1: Add Sonarr env vars to docker-compose.yml

**Files:**
- Modify: `docker-compose.yml:307-323` (monitor service environment block)

- [ ] **Step 1: Add SONARR_URL and SONARR_API_KEY to monitor service environment**

In `docker-compose.yml`, in the `monitor:` service `environment:` section, add after the `RADARR_API_KEY` line:

```yaml
      - SONARR_URL=http://sonarr:8989
      - SONARR_API_KEY=${SONARR_API_KEY}
```

Also add `sonarr` to the `depends_on:` list for the monitor service:

```yaml
    depends_on:
      - qbittorrent
      - sonarr
```

- [ ] **Step 2: Verify the .env file on NAS has SONARR_API_KEY**

Run:
```bash
ssh -T root@synas.local 'grep SONARR_API_KEY /volume2/docker/mediastack/.env'
```
Expected: `SONARR_API_KEY=1243f75b775d4de485f8cb1ec077c7bd` (or similar)

- [ ] **Step 3: Commit**

```bash
git add docker-compose.yml
git commit -m "Add Sonarr env vars to monitor service"
```

---

### Task 2: Add Sonarr API helpers to bot.py

**Files:**
- Modify: `monitor/bot.py` (add env vars at top, add Sonarr helper functions)

- [ ] **Step 1: Add Sonarr env vars after existing RADARR vars (line 17)**

After line 17 (`RADARR_KEY = ...`), add:

```python
SONARR_URL = os.environ.get("SONARR_URL", "http://sonarr:8989")
SONARR_KEY = os.environ.get("SONARR_API_KEY", "")
```

- [ ] **Step 2: Add Sonarr API helper functions after the existing `radarr_post` function (after line 109)**

```python
# ── Sonarr ──────────────────────────────────────────────────────────────────

def sonarr_get(endpoint):
    return api_request(f"{SONARR_URL}/api/v3/{endpoint}",
                       headers={"X-Api-Key": SONARR_KEY})


def sonarr_post(endpoint, data):
    return api_request(f"{SONARR_URL}/api/v3/{endpoint}", data=data,
                       headers={"X-Api-Key": SONARR_KEY})


def sonarr_put(endpoint, data):
    return api_request(f"{SONARR_URL}/api/v3/{endpoint}", data=data,
                       headers={"X-Api-Key": SONARR_KEY}, method="PUT")


def search_shows(query):
    encoded = urllib.parse.quote(query)
    return sonarr_get(f"series/lookup?term={encoded}") or []


def add_show(tvdb_id, lookup_result):
    """Add a show to Sonarr with all seasons unmonitored."""
    roots = sonarr_get("rootfolder") or []
    if not roots:
        return None, "No root folder configured in Sonarr"

    profiles = sonarr_get("qualityprofile") or []
    profile_id = 4  # HD-1080p
    if not any(p["id"] == 4 for p in profiles):
        profile_id = profiles[0]["id"] if profiles else 1

    existing = sonarr_get("series") or []
    for s in existing:
        if s.get("tvdbId") == tvdb_id:
            return s, "already_exists"

    show = lookup_result.copy()
    show["qualityProfileId"] = profile_id
    show["rootFolderPath"] = roots[0]["path"]
    show["monitored"] = True
    show["seasonFolder"] = True
    show["addOptions"] = {"monitor": "none"}
    for season in show.get("seasons", []):
        season["monitored"] = False

    result = sonarr_post("series", show)
    if result and result.get("id"):
        return result, "added"
    return None, "Failed to add show"


def monitor_season(series_id, season_number):
    """Set a season to monitored and trigger a search."""
    series = sonarr_get(f"series/{series_id}")
    if not series:
        return False

    for season in series.get("seasons", []):
        if season["seasonNumber"] == season_number:
            season["monitored"] = True

    sonarr_put(f"series/{series_id}", series)

    sonarr_post("command", {
        "name": "SeasonSearch",
        "seriesId": series_id,
        "seasonNumber": season_number,
    })
    return True


def get_season_info(series):
    """Build season display info from a series object."""
    seasons = []
    for s in series.get("seasons", []):
        num = s["seasonNumber"]
        if num == 0:
            continue
        monitored = s.get("monitored", False)
        stats = s.get("statistics", {})
        total_eps = stats.get("totalEpisodeCount", 0)
        have_eps = stats.get("episodeFileCount", 0)
        pct = stats.get("percentOfEpisodes", 0)
        seasons.append({
            "number": num,
            "monitored": monitored,
            "total_eps": total_eps,
            "have_eps": have_eps,
            "pct": pct,
        })
    return seasons
```

- [ ] **Step 3: Verify syntax**

Run:
```bash
python3 -c "import py_compile; py_compile.compile('monitor/bot.py', doraise=True)"
```
Expected: no output (success)

- [ ] **Step 4: Commit**

```bash
git add monitor/bot.py
git commit -m "Add Sonarr API helpers to bot"
```

---

### Task 3: Add pending state dicts and `/show` command handler

**Files:**
- Modify: `monitor/bot.py` (add state dicts, add `handle_show` function)

- [ ] **Step 1: Add new state dicts after existing `pending_searches` (line 25)**

After line 25 (`pending_searches = {}`), add:

```python
pending_show_searches = {}  # chat_id -> list of show search results
pending_season_picks = {}   # chat_id -> {"series_id": int, "title": str}
```

- [ ] **Step 2: Add `handle_show` function after `handle_downloads` (after line 251)**

```python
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

    buttons = []
    for i, s in enumerate(results):
        title = s.get("title", "Unknown")
        year = s.get("year", "?")
        network = s.get("network", "")
        label = f"{title} ({year})"
        if network:
            label += f" — {network}"
        buttons.append([{"text": label, "callback_data": f"show:{i}"}])

    buttons.append([{"text": "❌ Cancel", "callback_data": "cancel"}])

    tg_send(chat_id, "Select a show to add:", {"inline_keyboard": buttons})
```

- [ ] **Step 3: Verify syntax**

Run:
```bash
python3 -c "import py_compile; py_compile.compile('monitor/bot.py', doraise=True)"
```

- [ ] **Step 4: Commit**

```bash
git add monitor/bot.py
git commit -m "Add /show command handler with search UI"
```

---

### Task 4: Add season selection UI and `/season` command

**Files:**
- Modify: `monitor/bot.py` (add `send_season_picker` helper, add `handle_season`)

- [ ] **Step 1: Add `send_season_picker` helper after `handle_show`**

```python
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
```

- [ ] **Step 2: Add `handle_season` command handler after `send_season_picker`**

```python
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
```

- [ ] **Step 3: Verify syntax**

Run:
```bash
python3 -c "import py_compile; py_compile.compile('monitor/bot.py', doraise=True)"
```

- [ ] **Step 4: Commit**

```bash
git add monitor/bot.py
git commit -m "Add season picker UI and /season command"
```

---

### Task 5: Add callback handlers for show/season buttons

**Files:**
- Modify: `monitor/bot.py` (extend `handle_callback` function)

- [ ] **Step 1: Add show/season callback handling inside `handle_callback`, after the existing `add:` block (after line 283)**

Add these blocks before the closing of `handle_callback`:

```python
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
        tg_edit_message(chat_id, msg_id, f"⏳ Adding <b>{title} ({year})</b>...")

        result, status = add_show(tvdb_id, show_data)
        pending_show_searches.pop(chat_id, None)

        if result is None:
            tg_edit_message(chat_id, msg_id, f"⚠️ {status}")
            return

        if status == "already_exists":
            tg_edit_message(chat_id, msg_id, f"📺 <b>{title}</b> is already in your library.")
            send_season_picker(chat_id, result, is_new=False)
            return

        tg_edit_message(chat_id, msg_id, f"✅ Added <b>{title} ({year})</b>")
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
```

- [ ] **Step 2: Verify syntax**

Run:
```bash
python3 -c "import py_compile; py_compile.compile('monitor/bot.py', doraise=True)"
```

- [ ] **Step 3: Commit**

```bash
git add monitor/bot.py
git commit -m "Add callback handlers for show/season selection"
```

---

### Task 6: Wire up commands and register with Telegram

**Files:**
- Modify: `monitor/bot.py` (update `process_update`, `register_commands`, `handle_start`)

- [ ] **Step 1: Add `/show` and `/season` routing to `process_update`**

In the `process_update` function, add these two blocks after the `/movie` handler (after line 388):

```python
    elif text.startswith("/show"):
        query = text[5:].strip()
        handle_show(chat_id, query)
    elif text.startswith("/season"):
        query = text[7:].strip()
        handle_season(chat_id, query)
```

- [ ] **Step 2: Update `register_commands` to include new commands**

Replace the `register_commands` function:

```python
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
    api_request(f"https://api.telegram.org/bot{BOT_TOKEN}/setMyDescription", {
        "description": "Media download bot. Search for movies and TV shows to add to your library."
    })
    api_request(f"https://api.telegram.org/bot{BOT_TOKEN}/setMyShortDescription", {
        "short_description": "Search, download, and stream movies & TV shows"
    })
    log.info("Bot commands registered")
```

- [ ] **Step 3: Update `handle_start` to list new commands**

Replace the `handle_start` function:

```python
def handle_start(chat_id):
    tg_send(chat_id, (
        "🎬 <b>Media Stack Bot</b>\n\n"
        "Commands:\n"
        "/movie &lt;title&gt; — search and add a movie\n"
        "/show &lt;title&gt; — search and add a TV show\n"
        "/season &lt;title&gt; — download more seasons\n"
        "/downloads — show active downloads\n"
        "/help — show this message"
    ))
```

- [ ] **Step 4: Update startup message in `main`**

Replace the startup notification block (around line 456):

```python
    if CHAT_ID:
        tg_send(CHAT_ID, (
            "🎬 <b>Media Stack Bot is ready!</b>\n\n"
            "Send a movie title or use /movie to search.\n"
            "Use /show to add a TV show.\n"
            "Use /downloads to check active downloads."
        ))
```

- [ ] **Step 5: Add Sonarr connection check to `main`**

In the `main` function, after the qBittorrent connection wait block (after line 446), add:

```python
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
```

- [ ] **Step 6: Verify syntax**

Run:
```bash
python3 -c "import py_compile; py_compile.compile('monitor/bot.py', doraise=True)"
```

- [ ] **Step 7: Commit**

```bash
git add monitor/bot.py
git commit -m "Wire up /show and /season commands, update help text"
```

---

### Task 7: Deploy and verify on NAS

- [ ] **Step 1: Copy updated files to NAS**

```bash
scp -O monitor/bot.py root@synas.local:/volume2/docker/mediastack/monitor/bot.py
scp -O docker-compose.yml root@synas.local:/volume2/docker/mediastack/docker-compose.yml
```

- [ ] **Step 2: Rebuild and restart monitor**

```bash
ssh -T root@synas.local 'cd /volume2/docker/mediastack && /volume2/@appstore/ContainerManager/usr/bin/docker compose up -d --build monitor'
```

- [ ] **Step 3: Verify monitor starts cleanly**

```bash
ssh -T root@synas.local '/volume2/@appstore/ContainerManager/usr/bin/docker logs --tail 20 monitor'
```

Expected: "Sonarr connected", "Bot commands registered", "Bot polling started", no errors.

- [ ] **Step 4: Test `/show` in Telegram**

1. Send `/show Snowfall` in Telegram
2. Verify: shows search results with inline buttons
3. Tap a show → verify it gets added to Sonarr with season picker
4. Tap a season → verify it starts downloading (check qBittorrent)
5. Tap "Done" → verify confirmation message

- [ ] **Step 5: Test `/season` in Telegram**

1. Send `/season Snowfall` in Telegram
2. Verify: shows season picker with already-downloaded seasons marked
3. Tap an unmonitored season → verify search triggers
4. Tap "Done" → verify confirmation

- [ ] **Step 6: Test edge cases**

1. `/show` with no query → should show usage hint
2. `/show xyznonexistent999` → should show "No results found"
3. `/show Snowfall` when already in library → should say "already in your library" and show season picker
4. `/season nonexistent` → should say "No show found, use /show"

- [ ] **Step 7: Final commit if any fixes needed**

```bash
git add -A && git commit -m "Fix deployment issues from testing"
```
