# Season-by-Season Show Downloads via Telegram

## Problem

When a show is added to Sonarr, all seasons download automatically. This wastes bandwidth/storage and spams Telegram notifications. Users want to pick which seasons to download and add more later.

## Design

### 1. Sonarr Add Behavior

When adding a show via the bot, use `addOptions.monitor = "none"` so no seasons are auto-searched on add. The bot then explicitly monitors and triggers search for only the user-selected seasons.

The latest season is always set to monitored so new episodes auto-download going forward.

### 2. Telegram Bot Changes (`bot.py`)

**New env vars needed in docker-compose.yml (monitor service):**
- `SONARR_URL=http://sonarr:8989`
- `SONARR_API_KEY=${SONARR_API_KEY}`

**New commands:**

#### `/show <title>` — Add a new show

1. Search Sonarr lookup API: `GET /api/v3/series/lookup?term=<query>`
2. Display top 5 results as inline buttons (title + year + network)
3. User picks a show → add to Sonarr via `POST /api/v3/series` with:
   - `monitored: true`
   - `addOptions.monitor: "none"` (suppresses auto-search for all episodes)
   - `seasons[].monitored: false` for all seasons initially
4. Fetch season list, display as buttons:
   ```
   Breaking Bad (2008) — 5 seasons
   [ Season 1 (7 eps) ]
   [ Season 2 (13 eps) ]
   [ Season 3 (13 eps) ]
   [ Season 4 (13 eps) ]
   [ Season 5 (16 eps) ]
   [ ✅ Done ]
   ```
5. User taps a season → bot calls:
   - `PUT /api/v3/series` to set that season's `monitored: true`
   - `POST /api/v3/command` with `{ name: "SeasonSearch", seriesId, seasonNumber }` to trigger download
   - Update button text to "✓ Season X (searching...)"
6. User can select multiple seasons, then tap "Done"

#### `/season <title>` — Add seasons to an existing show

1. Search existing library: `GET /api/v3/series` and filter by title match
2. If multiple matches, show selection buttons
3. Display season list with current status:
   ```
   Breaking Bad (2008)
   [ ✓ Season 1 — downloaded ]
   [ ✓ Season 2 — downloaded ]
   [   Season 3 (13 eps) ]
   [   Season 4 (13 eps) ]
   [   Season 5 (16 eps) ]
   [ ✅ Done ]
   ```
4. Tapping an unmonitored season → same monitor + search flow as `/show`
5. Already-monitored seasons are shown but not tappable

**Callback data format:**
- `show:<index>` — select show from search results
- `ssn:<seriesId>:<seasonNumber>` — toggle a season on
- `ssndone:<seriesId>` — finish season selection
- Existing `add:<index>` and `cancel` unchanged

**State tracking:**
- `pending_show_searches: dict[chat_id, list]` — show search results awaiting selection
- `pending_season_picks: dict[chat_id, dict]` — series info for season selection UI

### 3. Register New Commands

Update `register_commands()` to include:
- `show` — "Search and add a TV show"
- `season` — "Download more seasons for an existing show"

Update `/help` and `/start` text.

### 4. Bare Text Handling

Currently bare text triggers a movie search. Keep this behavior — shows require the explicit `/show` prefix to avoid ambiguity.

### 5. What Doesn't Change

- `monitor.py` — download milestone notifications are media-agnostic (they watch qBittorrent, not Radarr/Sonarr), so they work for show downloads with no changes
- `/movie` command — unchanged
- `/downloads` — unchanged (already shows all active qBittorrent torrents)
- Searcharr container — still runs independently; no conflict since it uses a separate bot token or the same one is fine as long as commands don't overlap (Searcharr uses its own command set)
