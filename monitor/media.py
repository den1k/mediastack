#!/usr/bin/env python3
"""
Shared Radarr / Sonarr / qBittorrent helpers.

Used by the Telegram bot (bot.py) and the authenticated HTTP/MCP API (api.py).
Keep add/search behaviour identical to the Telegram flow so both paths drive
the same pipeline.
"""

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger("media")

RADARR_URL = os.environ.get("RADARR_URL", "http://radarr:7878")
RADARR_KEY = os.environ.get("RADARR_API_KEY", "")
SONARR_URL = os.environ.get("SONARR_URL", "http://sonarr:8989")
SONARR_KEY = os.environ.get("SONARR_API_KEY", "")
QB_URL = os.environ.get("QB_URL", "http://gluetun:8080")
QB_USER = os.environ.get("QB_USER", "admin")
QB_PASS = os.environ.get("QB_PASS", "mediastack2026")

ACTIVE_STATES = ("downloading", "stalledDL", "metaDL", "forcedDL", "queuedDL")
HD1080_PROFILE_ID = 4

_qb_cookie = None
_qb_ready = False


# ── HTTP ─────────────────────────────────────────────────────────────────────

def _redact(url):
    """Mask secrets that live in URLs (Telegram bot token, Plex token) before logging."""
    url = re.sub(r"/bot[^/]+/", "/bot<redacted>/", url)
    return re.sub(r"(X-Plex-Token=)[^&]+", r"\1<redacted>", url)


def api_request(url, data=None, headers=None, method=None):
    """Generic HTTP request, returns parsed JSON or None."""
    if data is not None and isinstance(data, (dict, list)):
        data = json.dumps(data).encode()
        headers = headers or {}
        headers["Content-Type"] = "application/json"
    elif data is not None and isinstance(data, str):
        data = data.encode()
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        resp = urllib.request.urlopen(req, timeout=15)
        body = resp.read()
        return json.loads(body) if body else None
    except urllib.error.HTTPError as e:
        log.error(f"HTTP {e.code} for {_redact(url)}: {e.read().decode()[:200]}")
    except Exception as e:
        log.error(f"Request failed {_redact(url)}: {e}")
    return None


def format_size(b):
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


def get_poster_url(result):
    url = result.get("remotePoster", "")
    if not url:
        for img in result.get("images", []):
            if img.get("coverType") == "poster" and img.get("remoteUrl"):
                url = img["remoteUrl"]
                break
    return url


def _pick_quality_profile(profiles):
    if any(p["id"] == HD1080_PROFILE_ID for p in profiles):
        return HD1080_PROFILE_ID
    return profiles[0]["id"] if profiles else 1


# ── Radarr ───────────────────────────────────────────────────────────────────

def radarr_get(endpoint):
    return api_request(f"{RADARR_URL}/api/v3/{endpoint}",
                       headers={"X-Api-Key": RADARR_KEY})


def radarr_post(endpoint, data):
    return api_request(f"{RADARR_URL}/api/v3/{endpoint}", data=data,
                       headers={"X-Api-Key": RADARR_KEY})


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


def lookup_shows(query):
    """Sonarr lookup; None if Sonarr is unreachable or rejects the request."""
    encoded = urllib.parse.quote(query)
    return sonarr_get(f"series/lookup?term={encoded}")


def search_shows(query):
    return lookup_shows(query) or []


def add_show(tvdb_id, lookup_result):
    """Add a show to Sonarr with all seasons unmonitored."""
    roots = sonarr_get("rootfolder") or []
    if not roots:
        return None, "No root folder configured in Sonarr"

    profiles = sonarr_get("qualityprofile") or []
    profile_id = _pick_quality_profile(profiles)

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


def wait_for_series_refresh(series_id, timeout=30, poll=1.0):
    """Block until Sonarr's post-add RefreshSeries for this series finishes.

    Adding a series queues a RefreshSeries that applies addOptions
    {"monitor": "none"} asynchronously. Monitoring seasons before it finishes
    gets silently reverted, so the season search finds nothing to grab.
    Returns True once it has finished, False on timeout.
    """
    deadline = time.time() + timeout
    while True:
        refreshes = [
            c for c in (sonarr_get("command") or [])
            if c.get("name") == "RefreshSeries"
            and (series_id in ((c.get("body") or {}).get("seriesIds") or [])
                 or (c.get("body") or {}).get("seriesId") == series_id)
        ]
        if refreshes and all(c.get("status") not in ("queued", "started") for c in refreshes):
            return True
        if time.time() >= deadline:
            log.warning(f"RefreshSeries for series {series_id} not finished after {timeout}s")
            return False
        time.sleep(poll)


def monitor_season(series_id, season_number):
    """Set a season to monitored and trigger a search."""
    series = sonarr_get(f"series/{series_id}")
    if not series:
        return False

    # Sonarr forces series-level monitored=False when a show is added with
    # addOptions {"monitor": "none"} (see add_show). Without restoring it here,
    # the season search runs once but RSS/auto-search never picks the show up.
    series["monitored"] = True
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
        stats = s.get("statistics") or {}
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


def lookup_movies(query):
    """Radarr lookup; None if Radarr is unreachable or rejects the request."""
    encoded = urllib.parse.quote(query)
    return radarr_get(f"movie/lookup?term={encoded}")


def search_movies(query):
    """Search for movies via Radarr."""
    return lookup_movies(query) or []


def add_movie(tmdb_id, title, year):
    """Add a movie to Radarr."""
    # Get root folder
    roots = radarr_get("rootfolder") or []
    if not roots:
        return False, "No root folder configured in Radarr"

    root_path = roots[0]["path"]

    # Get quality profile (prefer HD-1080p = id 4)
    profiles = radarr_get("qualityprofile") or []
    profile_id = _pick_quality_profile(profiles)

    # Check if already exists
    existing = radarr_get("movie") or []
    for m in existing:
        if m.get("tmdbId") == tmdb_id:
            return False, f"Already in library: {title}"

    # Look up full movie info
    results = search_movies(f"tmdb:{tmdb_id}")
    if not results:
        return False, "Could not find movie details"

    movie = results[0]
    movie["qualityProfileId"] = profile_id
    movie["rootFolderPath"] = root_path
    movie["monitored"] = True
    movie["addOptions"] = {"searchForMovie": True}

    result = radarr_post("movie", movie)
    if result and result.get("id"):
        return True, f"Added and searching: {title} ({year})"
    return False, "Failed to add movie"


# ── qBittorrent ──────────────────────────────────────────────────────────────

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


# ── Agent-facing summaries (used by api.py; Telegram still uses raw lookup) ──

def _truncate(text, limit=500):
    text = text or ""
    if len(text) > limit:
        return text[: limit - 3] + "..."
    return text


def library_movie_ids():
    return {m.get("tmdbId") for m in (radarr_get("movie") or []) if m.get("tmdbId")}


def library_show_ids():
    return {s.get("tvdbId") for s in (sonarr_get("series") or []) if s.get("tvdbId")}


def summarize_movie(m, in_library=None):
    tmdb_id = m.get("tmdbId")
    if in_library is None:
        in_library = False
    return {
        "type": "movie",
        "title": m.get("title", "Unknown"),
        "year": m.get("year"),
        "tmdbId": tmdb_id,
        "imdbId": m.get("imdbId"),
        "overview": _truncate(m.get("overview", "")),
        "poster": get_poster_url(m) or None,
        "inLibrary": bool(in_library),
        "status": m.get("status"),
        "hasFile": bool(m.get("hasFile")),
    }


def summarize_show(s, in_library=None):
    tvdb_id = s.get("tvdbId")
    if in_library is None:
        in_library = False
    return {
        "type": "show",
        "title": s.get("title", "Unknown"),
        "year": s.get("year"),
        "tvdbId": tvdb_id,
        "imdbId": s.get("imdbId"),
        "network": s.get("network") or None,
        "overview": _truncate(s.get("overview", "")),
        "poster": get_poster_url(s) or None,
        "inLibrary": bool(in_library),
        "status": s.get("status"),
        # Shows not yet in Sonarr: only season numbers are meaningful (lookup
        # results carry placeholder monitored/episode values).
        "seasons": get_season_info(s) if s.get("id")
        else [{"number": x["number"]} for x in get_season_info(s)],
    }


def search_media(query, media_type="all", limit=8):
    """Search movies and/or shows. Returns summarized candidates."""
    query = (query or "").strip()
    if not query:
        return {"ok": False, "error": "query is required"}
    media_type = (media_type or "all").lower()
    if media_type not in ("movie", "show", "all"):
        return {"ok": False, "error": "type must be movie, show, or all"}
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 8
    limit = max(1, min(limit, 20))

    results = []
    unavailable = []
    if media_type in ("movie", "all"):
        movies = lookup_movies(query)
        if movies is None:
            unavailable.append("Radarr")
        else:
            known = library_movie_ids()
            for m in movies[:limit]:
                results.append(summarize_movie(m, in_library=m.get("tmdbId") in known))
    if media_type in ("show", "all"):
        shows = lookup_shows(query)
        if shows is None:
            unavailable.append("Sonarr")
        else:
            known = library_show_ids()
            for s in shows[:limit]:
                results.append(summarize_show(s, in_library=s.get("tvdbId") in known))
    if unavailable and not results:
        return {"ok": False, "error": f"{' and '.join(unavailable)} unavailable; search failed"}
    out = {"ok": True, "query": query, "type": media_type, "results": results}
    if unavailable:
        out["warning"] = f"{' and '.join(unavailable)} unavailable; results are incomplete"
    return out


def _normalize_seasons(seasons, available):
    """Return a list of season numbers, or (None, error)."""
    if seasons is None:
        return [], None
    if isinstance(seasons, str) and seasons.lower() == "all":
        return [s["number"] for s in available], None
    if not isinstance(seasons, list):
        return None, "seasons must be a list of integers or \"all\""
    out = []
    available_nums = {s["number"] for s in available}
    for item in seasons:
        try:
            num = int(item)
        except (TypeError, ValueError):
            return None, f"invalid season number: {item!r}"
        if num == 0:
            continue
        if available and num not in available_nums:
            return None, f"season {num} does not exist for this show"
        out.append(num)
    return out, None


def request_movie(tmdb_id):
    try:
        tmdb_id = int(tmdb_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "tmdbId must be an integer"}

    results = lookup_movies(f"tmdb:{tmdb_id}")
    if results is None:
        return {"ok": False, "error": "Radarr unavailable; could not look up movie"}
    if not results:
        return {"ok": False, "error": f"Movie not found for tmdbId {tmdb_id}"}
    movie = results[0]
    title = movie.get("title", "Unknown")
    year = movie.get("year", "?")
    ok, msg = add_movie(tmdb_id, title, year)
    already = (not ok) and msg.startswith("Already in library")
    return {
        "ok": ok or already,
        "alreadyExists": already,
        "message": msg,
        "type": "movie",
        "title": title,
        "year": year,
        "tmdbId": tmdb_id,
    }


def request_show(tvdb_id, seasons=None):
    try:
        tvdb_id = int(tvdb_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "tvdbId must be an integer"}

    results = lookup_shows(f"tvdb:{tvdb_id}")
    if results is None:
        return {"ok": False, "error": "Sonarr unavailable; could not look up show"}
    if not results:
        return {"ok": False, "error": f"Show not found for tvdbId {tvdb_id}"}
    lookup = results[0]
    title = lookup.get("title", "Unknown")
    year = lookup.get("year", "?")

    result, status = add_show(tvdb_id, lookup)
    if result is None:
        return {"ok": False, "error": status, "type": "show", "title": title, "tvdbId": tvdb_id}

    series_id = result["id"]
    series = sonarr_get(f"series/{series_id}") or result
    available = get_season_info(series)
    season_nums, err = _normalize_seasons(seasons, available)
    if err:
        return {"ok": False, "error": err, "type": "show", "title": title, "tvdbId": tvdb_id, "seasons": available}

    monitored = []
    if season_nums:
        if status == "added":
            wait_for_series_refresh(series_id)
        for num in season_nums:
            if monitor_season(series_id, num):
                monitored.append(num)
        series = sonarr_get(f"series/{series_id}") or series
        available = get_season_info(series)

    added = status == "added"
    if season_nums:
        message = (
            f"{'Added' if added else 'Already in library'}: {title} ({year}). "
            f"Searching seasons: {', '.join(str(n) for n in monitored)}"
        )
    elif added:
        message = (
            f"Added {title} ({year}) with no seasons downloading yet. "
            "Call request again with seasons (list of numbers, or \"all\")."
        )
    else:
        message = (
            f"{title} is already in your library. "
            "Pass seasons to download (list of numbers, or \"all\")."
        )

    return {
        "ok": True,
        "alreadyExists": status == "already_exists",
        "message": message,
        "type": "show",
        "title": title,
        "year": year,
        "tvdbId": tvdb_id,
        "seriesId": series_id,
        "seasonsRequested": monitored,
        "seasons": available,
    }


def request_media(media_type, tmdb_id=None, tvdb_id=None, seasons=None):
    media_type = (media_type or "").lower()
    if media_type == "movie":
        if tmdb_id is None:
            return {"ok": False, "error": "tmdbId is required for movies"}
        return request_movie(tmdb_id)
    if media_type == "show":
        if tvdb_id is None:
            return {"ok": False, "error": "tvdbId is required for shows"}
        return request_show(tvdb_id, seasons=seasons)
    return {"ok": False, "error": "type must be movie or show"}


def _torrent_snapshot(t):
    pct = (t.get("progress") or 0) * 100
    return {
        "name": t.get("name"),
        "state": t.get("state"),
        "progress": round(pct, 1),
        "size": format_size(t.get("total_size", 0)),
        "speed": format_speed(t.get("dlspeed", 0)),
        "eta": format_eta(t.get("eta", 0)),
        "category": t.get("category") or None,
        "hash": t.get("hash"),
    }


def list_downloads():
    torrents = qb_torrents()
    active = [t for t in torrents if t.get("state") in ACTIVE_STATES]
    return {
        "ok": True,
        "count": len(active),
        "downloads": [_torrent_snapshot(t) for t in active],
    }


def _queue_records(kind):
    getter = radarr_get if kind == "movie" else sonarr_get
    # Default page size is 10; ask for enough to cover the whole queue.
    payload = getter("queue?pageSize=1000") or {}
    if isinstance(payload, list):
        return payload
    return payload.get("records") or []


def _match_torrents(queue_records):
    """Torrents belonging to the given Radarr/Sonarr queue records.

    Matches on downloadId (the qBittorrent info-hash) rather than names,
    which differ in punctuation and collide for short titles.
    """
    ids = {(r.get("downloadId") or "").lower() for r in queue_records}
    ids.discard("")
    if not ids:
        return []
    return [_torrent_snapshot(t) for t in qb_torrents()
            if (t.get("hash") or "").lower() in ids]


def get_movie_status(tmdb_id):
    try:
        tmdb_id = int(tmdb_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "tmdbId must be an integer"}

    movie = None
    for m in radarr_get("movie") or []:
        if m.get("tmdbId") == tmdb_id:
            movie = m
            break
    if not movie:
        return {
            "ok": True,
            "type": "movie",
            "tmdbId": tmdb_id,
            "state": "not_requested",
            "message": "Not in Radarr library. Search then request it.",
        }

    title = movie.get("title", "Unknown")
    queue_hits = [
        rec for rec in _queue_records("movie")
        if (rec.get("movie") or {}).get("tmdbId") == tmdb_id
        or rec.get("movieId") == movie.get("id")
    ]
    queue_hit = queue_hits[0] if queue_hits else None

    if movie.get("hasFile"):
        state = "available"
        message = f"{title} is on disk and should be on Plex."
    elif queue_hit:
        state = "downloading"
        message = f"{title} is downloading ({queue_hit.get('status') or 'queued'})."
    elif movie.get("monitored"):
        state = "searching"
        message = f"{title} is in the library and Radarr is searching."
    else:
        state = "unmonitored"
        message = f"{title} is in the library but not monitored."

    return {
        "ok": True,
        "type": "movie",
        "title": title,
        "year": movie.get("year"),
        "tmdbId": tmdb_id,
        "state": state,
        "hasFile": bool(movie.get("hasFile")),
        "monitored": bool(movie.get("monitored")),
        "message": message,
        "downloads": _match_torrents(queue_hits),
    }


def get_show_status(tvdb_id):
    try:
        tvdb_id = int(tvdb_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "tvdbId must be an integer"}

    series = None
    for s in sonarr_get("series") or []:
        if s.get("tvdbId") == tvdb_id:
            series = s
            break
    if not series:
        return {
            "ok": True,
            "type": "show",
            "tvdbId": tvdb_id,
            "state": "not_requested",
            "message": "Not in Sonarr library. Search then request it.",
        }

    title = series.get("title", "Unknown")
    seasons = get_season_info(series)
    monitored_seasons = [s for s in seasons if s["monitored"]]
    incomplete = [s for s in monitored_seasons if s["have_eps"] < s["total_eps"]]
    series_id = series.get("id")
    queue_hits = [
        rec for rec in _queue_records("show")
        if rec.get("seriesId") == series_id
        or (rec.get("series") or {}).get("tvdbId") == tvdb_id
    ]
    if not monitored_seasons:
        state = "idle"
        message = f"{title} is in the library with no seasons monitored."
    elif not incomplete:
        state = "available"
        message = f"{title} requested seasons are on disk."
    elif queue_hits:
        state = "downloading"
        n = len({r.get("downloadId") or id(r) for r in queue_hits})
        message = f"{title} has {n} download(s) in progress."
    else:
        state = "searching"
        message = (
            f"{title} has monitored seasons missing episodes; nothing is "
            "downloading yet (Sonarr is searching, or episodes haven't aired)."
        )

    return {
        "ok": True,
        "type": "show",
        "title": title,
        "year": series.get("year"),
        "tvdbId": tvdb_id,
        "seriesId": series.get("id"),
        "state": state,
        "message": message,
        "seasons": seasons,
        "downloads": _match_torrents(queue_hits),
    }


def get_request_status(media_type=None, tmdb_id=None, tvdb_id=None):
    """Status of a requested title, or all active downloads if no id given."""
    media_type = (media_type or "").lower() or None
    if tmdb_id is not None or media_type == "movie":
        if tmdb_id is None:
            return {"ok": False, "error": "tmdbId is required for movie status"}
        return get_movie_status(tmdb_id)
    if tvdb_id is not None or media_type == "show":
        if tvdb_id is None:
            return {"ok": False, "error": "tvdbId is required for show status"}
        return get_show_status(tvdb_id)
    downloads = list_downloads()
    return {
        "ok": True,
        "state": "downloads",
        "message": f"{downloads['count']} active download(s).",
        "downloads": downloads["downloads"],
    }


# ── Deletion (preview, then confirm) ────────────────────────────────────────
#
# Every delete is two calls. Without a matching `confirm` code nothing is
# touched: the call returns a preview (title, size, files, downloads to
# cancel) and a code. The code is an HMAC over exactly what the preview
# showed, so it stops working if the target or its state changes, and it is
# keyed per process so codes can't be computed by a caller.

_CONFIRM_KEY = secrets.token_bytes(32)


def _confirm_code(*parts):
    msg = "|".join(str(p) for p in parts).encode()
    return hmac.new(_CONFIRM_KEY, msg, hashlib.sha256).hexdigest()[:12]


def _delete(url, api_key, data=None):
    """DELETE request; True on 2xx. (api_request can't tell an empty
    success body from a failure.)"""
    body = json.dumps(data).encode() if data is not None else None
    headers = {"X-Api-Key": api_key}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method="DELETE")
    try:
        urllib.request.urlopen(req, timeout=30).read()
        return True
    except urllib.error.HTTPError as e:
        log.error(f"HTTP {e.code} for DELETE {_redact(url)}: {e.read().decode()[:200]}")
    except Exception as e:
        log.error(f"DELETE failed {_redact(url)}: {e}")
    return False


def _downloads_to_cancel(records, season_nums=None):
    """One queue record per torrent to cancel. With season_nums, a torrent is
    only cancelled if every season it feeds is being deleted (a multi-season
    pack keeps downloading for the seasons that stay)."""
    by_download = {}
    for r in records:
        by_download.setdefault(r.get("downloadId") or f"rec-{r.get('id')}", []).append(r)
    cancel = []
    for recs in by_download.values():
        if season_nums is not None:
            seasons = {r.get("seasonNumber", (r.get("episode") or {}).get("seasonNumber")) for r in recs}
            if not seasons <= set(season_nums):
                continue
        cancel.append(recs[0])
    return cancel


def _preview(message, code, **fields):
    return {"ok": True, "preview": True, "deleted": False, "confirm": code,
            "message": message + f" Nothing has been deleted. To delete, call again with confirm=\"{code}\".",
            **fields}


def delete_movie(tmdb_id, confirm=None):
    try:
        tmdb_id = int(tmdb_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "tmdbId must be an integer"}
    movie = next((m for m in radarr_get("movie") or [] if m.get("tmdbId") == tmdb_id), None)
    if not movie:
        return {"ok": False, "error": f"No movie with tmdbId {tmdb_id} in the library"}

    title = f"{movie.get('title', 'Unknown')} ({movie.get('year', '?')})"
    size = movie.get("sizeOnDisk") or 0
    queue = [r for r in _queue_records("movie") if r.get("movieId") == movie["id"]]
    cancel = _downloads_to_cancel(queue)
    code = _confirm_code("movie", tmdb_id, size, len(cancel))
    fields = {"type": "movie", "title": movie.get("title"), "year": movie.get("year"),
              "tmdbId": tmdb_id, "size": format_size(size), "downloadsToCancel": len(cancel)}
    if confirm != code:
        what = f"Will delete {title} from disk ({format_size(size)})"
        if cancel:
            what += f" and cancel {len(cancel)} download(s)"
        return _preview(what + ".", code, **fields)

    for r in cancel:
        _delete(f"{RADARR_URL}/api/v3/queue/{r['id']}?removeFromClient=true&blocklist=false", RADARR_KEY)
    if not _delete(f"{RADARR_URL}/api/v3/movie/{movie['id']}?deleteFiles=true&addImportExclusion=false", RADARR_KEY):
        return {"ok": False, "error": f"Radarr refused to delete {title}", **fields}
    return {"ok": True, "preview": False, "deleted": True,
            "message": f"Deleted {title} ({format_size(size)} freed).", **fields}


def delete_show(tvdb_id, seasons=None, confirm=None):
    try:
        tvdb_id = int(tvdb_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "tvdbId must be an integer"}
    series = next((s for s in sonarr_get("series") or [] if s.get("tvdbId") == tvdb_id), None)
    if not series:
        return {"ok": False, "error": f"No show with tvdbId {tvdb_id} in the library"}

    series_id = series["id"]
    title = f"{series.get('title', 'Unknown')} ({series.get('year', '?')})"
    fields = {"type": "show", "title": series.get("title"), "year": series.get("year"), "tvdbId": tvdb_id}
    queue = [r for r in _queue_records("show") if r.get("seriesId") == series_id]

    if seasons is None:
        size = (series.get("statistics") or {}).get("sizeOnDisk") or 0
        cancel = _downloads_to_cancel(queue)
        code = _confirm_code("show", tvdb_id, "all", size, len(cancel))
        fields.update(seasons="all", size=format_size(size), downloadsToCancel=len(cancel))
        if confirm != code:
            what = f"Will delete all of {title} from disk ({format_size(size)}) and remove it from Sonarr"
            if cancel:
                what += f", cancelling {len(cancel)} download(s)"
            return _preview(what + ".", code, **fields)
        for r in cancel:
            _delete(f"{SONARR_URL}/api/v3/queue/{r['id']}?removeFromClient=true&blocklist=false", SONARR_KEY)
        if not _delete(f"{SONARR_URL}/api/v3/series/{series_id}?deleteFiles=true&addImportListExclusion=false", SONARR_KEY):
            return {"ok": False, "error": f"Sonarr refused to delete {title}", **fields}
        return {"ok": True, "preview": False, "deleted": True,
                "message": f"Deleted {title} ({format_size(size)} freed).", **fields}

    nums, err = _normalize_seasons(seasons, get_season_info(series))
    if err:
        return {"ok": False, "error": err, **fields}
    if not nums:
        return {"ok": False, "error": "seasons must name at least one season (omit it to delete the whole show)", **fields}
    nums = sorted(set(nums))
    size = sum((s.get("statistics") or {}).get("sizeOnDisk") or 0
               for s in series.get("seasons", []) if s.get("seasonNumber") in nums)
    files = [f["id"] for f in sonarr_get(f"episodefile?seriesId={series_id}") or []
             if f.get("seasonNumber") in nums]
    cancel = _downloads_to_cancel(queue, season_nums=nums)
    code = _confirm_code("show", tvdb_id, ",".join(map(str, nums)), size, len(files), len(cancel))
    label = "season" + ("s " if len(nums) > 1 else " ") + ", ".join(map(str, nums))
    fields.update(seasons=nums, size=format_size(size), files=len(files), downloadsToCancel=len(cancel))
    if confirm != code:
        what = (f"Will delete {label} of {title}: {len(files)} file(s), {format_size(size)}, "
                f"and stop monitoring {'them' if len(nums) > 1 else 'it'} so it isn't re-downloaded")
        if cancel:
            what += f"; cancels {len(cancel)} download(s)"
        return _preview(what + ".", code, **fields)

    # Unmonitor first so Sonarr doesn't immediately grab the files again.
    full = sonarr_get(f"series/{series_id}")
    if not full:
        return {"ok": False, "error": "Sonarr unavailable", **fields}
    for s in full.get("seasons", []):
        if s.get("seasonNumber") in nums:
            s["monitored"] = False
    sonarr_put(f"series/{series_id}", full)
    for r in cancel:
        _delete(f"{SONARR_URL}/api/v3/queue/{r['id']}?removeFromClient=true&blocklist=false", SONARR_KEY)
    if files and not _delete(f"{SONARR_URL}/api/v3/episodefile/bulk", SONARR_KEY,
                             data={"episodeFileIds": files}):
        return {"ok": False, "error": f"Sonarr refused to delete the files for {label} of {title}", **fields}
    return {"ok": True, "preview": False, "deleted": True,
            "message": f"Deleted {label} of {title} ({format_size(size)} freed).", **fields}


def delete_media(media_type, tmdb_id=None, tvdb_id=None, seasons=None, confirm=None):
    media_type = (media_type or "").lower()
    if media_type == "movie":
        if tmdb_id is None:
            return {"ok": False, "error": "tmdbId is required for movies"}
        return delete_movie(tmdb_id, confirm=confirm)
    if media_type == "show":
        if tvdb_id is None:
            return {"ok": False, "error": "tvdbId is required for shows"}
        return delete_show(tvdb_id, seasons=seasons, confirm=confirm)
    return {"ok": False, "error": "type must be movie or show"}
