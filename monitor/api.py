#!/usr/bin/env python3
"""
Authenticated HTTP + MCP API for requesting movies/shows.

Wraps the same Radarr/Sonarr/qBittorrent helpers the Telegram bot uses
(media.py). Telegram polling is untouched; this process only serves HTTP.

Auth: Authorization: Bearer <BOT_API_TOKEN>  or  X-Api-Key: <BOT_API_TOKEN>
Do not expose port 8787 on the public internet — LAN or Tailscale only.
"""

import hashlib
import hmac
import json
import logging
import os
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import media

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger("api")

BOT_API_TOKEN = os.environ.get("BOT_API_TOKEN", "").strip()
BOT_API_PORT = int(os.environ.get("BOT_API_PORT", "8787"))
MAX_BODY = 64 * 1024
RATE_LIMIT = 60  # requests per window per IP
RATE_WINDOW = 60

_rate = {}  # ip -> [timestamps]
_rate_lock = threading.Lock()


MCP_TOOLS = [
    {
        "name": "search_media",
        "description": (
            "Look up movies (TMDB via Radarr) and/or TV shows (TVDB via Sonarr). "
            "Matching is by catalogue title only: leave out channel/studio words "
            "like BBC, Netflix or HBO, and genre words like documentary. Titles "
            "often differ by region (BBC's international 'Ancient Earth' is "
            "listed as 'Earth' (2023)), so if nothing fits, work out the "
            "catalogue title from what you know and search again. Exact lookups "
            "by id also work: 'imdb:tt0903747' (movies and shows), "
            "'tvdb:81189' (shows), 'tmdb:157336' (movies). Returns candidates "
            "with title, year, tmdbId/tvdbId, imdbId, network, overview, season "
            "numbers (shows) and whether the title is already in the library. "
            "Use year, network and overview to pick the right one; if two "
            "candidates are plausible, ask the user. Then call request_media "
            "with its id."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Catalogue title (no channel names), or imdb:/tvdb:/tmdb: id lookup",
                },
                "type": {
                    "type": "string",
                    "enum": ["movie", "show", "all"],
                    "description": "Restrict to movies, shows, or both (default all)",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max results per type (1-20, default 8)",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "request_media",
        "description": (
            "Add a movie or TV show to the download pipeline (Radarr/Sonarr → "
            "qBittorrent). For movies pass tmdbId from search_media. For shows "
            "pass tvdbId; optionally pass seasons as a list of season numbers "
            "or \"all\". If seasons are omitted the show is added but nothing "
            "downloads until you request seasons."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "type": {"type": "string", "enum": ["movie", "show"]},
                "tmdbId": {"type": "integer", "description": "Movie TMDB id from search_media"},
                "tvdbId": {"type": "integer", "description": "Show TVDB id from search_media"},
                "seasons": {
                    "description": "Show seasons to download: list of ints, or \"all\"",
                },
            },
            "required": ["type"],
        },
    },
    {
        "name": "get_request_status",
        "description": (
            "Check download/library status. Pass type+tmdbId or type+tvdbId for "
            "a specific title. With no ids, returns active qBittorrent downloads."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "type": {"type": "string", "enum": ["movie", "show"]},
                "tmdbId": {"type": "integer"},
                "tvdbId": {"type": "integer"},
            },
        },
    },
    {
        "name": "delete_media",
        "description": (
            "Permanently delete a movie or show (or specific seasons) from the "
            "library: files are removed from disk and Plex, and any download "
            "in progress for it is cancelled. There is no undo; getting it "
            "back means downloading again. Two steps: call WITHOUT confirm "
            "first; nothing is deleted and you get a preview (title, size, "
            "files) plus a confirm code. Show the preview to the user and "
            "only call again with that confirm code after they explicitly "
            "say yes. For shows, pass seasons to delete only those seasons "
            "(they are also unmonitored so they don't re-download); omit "
            "seasons to delete the whole show. Use get_request_status or "
            "search_media first to get the right tmdbId/tvdbId."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "type": {"type": "string", "enum": ["movie", "show"]},
                "tmdbId": {"type": "integer", "description": "Movie TMDB id"},
                "tvdbId": {"type": "integer", "description": "Show TVDB id"},
                "seasons": {
                    "description": "Shows only: list of season numbers to delete; omit for the whole show",
                },
                "confirm": {
                    "type": "string",
                    "description": "Code from the preview call. Only send after the user confirmed.",
                },
            },
            "required": ["type"],
        },
    },
]


def token_configured():
    return bool(BOT_API_TOKEN)


def token_matches(provided):
    if not BOT_API_TOKEN or not provided:
        return False
    expected = hashlib.sha256(BOT_API_TOKEN.encode()).digest()
    given = hashlib.sha256(provided.encode()).digest()
    return hmac.compare_digest(expected, given)


def extract_token(headers):
    auth = headers.get("Authorization") or headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return (headers.get("X-Api-Key") or headers.get("x-api-key") or "").strip()


def rate_limited(ip):
    now = time.time()
    with _rate_lock:
        stamps = [t for t in _rate.get(ip, []) if now - t < RATE_WINDOW]
        if len(stamps) >= RATE_LIMIT:
            _rate[ip] = stamps
            return True
        stamps.append(now)
        _rate[ip] = stamps
        return False


def health_payload():
    return {
        "ok": True,
        "service": "mediastack-bot-api",
        "authConfigured": token_configured(),
    }


def handle_search(params):
    return media.search_media(
        query=params.get("q") or params.get("query"),
        media_type=params.get("type") or "all",
        limit=params.get("limit") or 8,
    )


def handle_request(body):
    if not isinstance(body, dict):
        return {"ok": False, "error": "JSON object body required"}
    return media.request_media(
        media_type=body.get("type"),
        tmdb_id=body.get("tmdbId", body.get("tmdb_id")),
        tvdb_id=body.get("tvdbId", body.get("tvdb_id")),
        seasons=body.get("seasons"),
    )


def handle_status(params):
    return media.get_request_status(
        media_type=params.get("type"),
        tmdb_id=params.get("tmdbId") or params.get("tmdb_id"),
        tvdb_id=params.get("tvdbId") or params.get("tvdb_id"),
    )


def _delete_args(d):
    return dict(
        media_type=d.get("type"),
        tmdb_id=d.get("tmdbId", d.get("tmdb_id")),
        tvdb_id=d.get("tvdbId", d.get("tvdb_id")),
        seasons=d.get("seasons"),
        confirm=d.get("confirm"),
    )


def handle_delete(body):
    if not isinstance(body, dict):
        return {"ok": False, "error": "JSON object body required"}
    return media.delete_media(**_delete_args(body))


def handle_downloads(_params=None):
    return media.list_downloads()


def mcp_call_tool(name, arguments):
    arguments = arguments or {}
    if name == "search_media":
        return media.search_media(
            query=arguments.get("query") or arguments.get("q"),
            media_type=arguments.get("type") or "all",
            limit=arguments.get("limit") or 8,
        )
    if name == "request_media":
        return media.request_media(
            media_type=arguments.get("type"),
            tmdb_id=arguments.get("tmdbId", arguments.get("tmdb_id")),
            tvdb_id=arguments.get("tvdbId", arguments.get("tvdb_id")),
            seasons=arguments.get("seasons"),
        )
    if name == "get_request_status":
        return media.get_request_status(
            media_type=arguments.get("type"),
            tmdb_id=arguments.get("tmdbId", arguments.get("tmdb_id")),
            tvdb_id=arguments.get("tvdbId", arguments.get("tvdb_id")),
        )
    if name == "delete_media":
        return media.delete_media(**_delete_args(arguments))
    return {"ok": False, "error": f"Unknown tool: {name}"}


def handle_mcp(body):
    if not isinstance(body, dict):
        return 400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    req_id = body.get("id")
    method = body.get("method")
    params = body.get("params") or {}

    if method == "initialize":
        return 200, {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "mediastack", "version": "1.0.0"},
            },
        }
    if method == "notifications/initialized" or method == "initialized":
        return 200, None
    if method == "ping":
        return 200, {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return 200, {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        result = mcp_call_tool(name, arguments)
        is_error = isinstance(result, dict) and result.get("ok") is False
        return 200, {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": json.dumps(result)}],
                "isError": is_error,
            },
        }
    return 200, {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def _query_dict(query):
    raw = urllib.parse.parse_qs(query or "", keep_blank_values=True)
    return {k: v[-1] if v else "" for k, v in raw.items()}


def dispatch(method, path, query, body, headers, client_ip):
    """
    Route an HTTP request. Returns (status_code, payload_or_None).
    payload None means empty body (used for MCP notifications).
    """
    path = path.rstrip("/") or "/"
    params = _query_dict(query)
    # Allow JSON body fields as an alternate way to pass GET params
    if method == "GET" and isinstance(body, dict):
        params = {**params, **{k: v for k, v in body.items() if v is not None}}

    if path == "/health":
        return 200, health_payload()

    if not token_configured():
        return 503, {"ok": False, "error": "BOT_API_TOKEN is not set; API disabled"}

    # Count every request (including bad tokens) so guessing is throttled too.
    if rate_limited(client_ip or "unknown"):
        return 429, {"ok": False, "error": "Rate limit exceeded"}

    if not token_matches(extract_token(headers)):
        return 401, {"ok": False, "error": "Unauthorized"}

    if path in ("/mcp", "/api/v1/mcp"):
        if method != "POST":
            return 405, {"ok": False, "error": "POST required"}
        return handle_mcp(body)

    if path in ("/api/v1/search", "/search"):
        if method != "GET":
            return 405, {"ok": False, "error": "GET required"}
        result = handle_search(params)
        return (200 if result.get("ok") else 400), result

    if path in ("/api/v1/request", "/request"):
        if method != "POST":
            return 405, {"ok": False, "error": "POST required"}
        result = handle_request(body)
        return (200 if result.get("ok") else 400), result

    if path in ("/api/v1/delete", "/delete"):
        if method != "POST":
            return 405, {"ok": False, "error": "POST required"}
        result = handle_delete(body)
        return (200 if result.get("ok") else 400), result

    if path in ("/api/v1/status", "/status"):
        if method != "GET":
            return 405, {"ok": False, "error": "GET required"}
        result = handle_status(params)
        return (200 if result.get("ok") else 400), result

    if path in ("/api/v1/downloads", "/downloads"):
        if method != "GET":
            return 405, {"ok": False, "error": "GET required"}
        result = handle_downloads()
        return 200, result

    return 404, {"ok": False, "error": "Not found"}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        log.info("%s - " + fmt, self.address_string(), *args)

    def _read_body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self.close_connection = True
            return "_bad_length"
        if length <= 0:
            return None
        if length > MAX_BODY:
            # Body is left unread; don't let it be parsed as the next request.
            self.close_connection = True
            return "_too_large"
        raw = self.rfile.read(length)
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype in ("application/json", "application/json-rpc") or raw[:1] in (b"{", b"["):
            try:
                return json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return "_invalid_json"
        return None

    def _send(self, status, payload, head=False):
        if payload is None:
            body = b""
        else:
            body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if body and not head:
            self.wfile.write(body)

    def _handle(self, method):
        parsed = urllib.parse.urlparse(self.path)
        body = self._read_body()
        if body == "_bad_length":
            self._send(400, {"ok": False, "error": "Invalid Content-Length"})
            return
        if body == "_too_large":
            self._send(413, {"ok": False, "error": "Request body too large"})
            return
        if body == "_invalid_json":
            self._send(400, {"ok": False, "error": "Invalid JSON"})
            return
        headers = {k: v for k, v in self.headers.items()}
        client_ip = self.client_address[0] if self.client_address else "unknown"
        try:
            status, payload = dispatch(method, parsed.path, parsed.query, body, headers, client_ip)
        except Exception as e:
            log.error(f"Handler error: {e}")
            status, payload = 500, {"ok": False, "error": "Internal error"}
        self._send(status, payload)

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_HEAD(self):
        parsed = urllib.parse.urlparse(self.path)
        if (parsed.path.rstrip("/") or "/") == "/health":
            self._send(200, health_payload(), head=True)
        else:
            self._send(405, {"ok": False, "error": "Method not allowed"}, head=True)


def serve(token=None, port=None):
    global BOT_API_TOKEN
    if token is not None:
        BOT_API_TOKEN = token
    httpd = ThreadingHTTPServer(("0.0.0.0", BOT_API_PORT if port is None else port), Handler)
    return httpd


def main():
    if not token_configured():
        # Still listen: /health reports authConfigured:false, everything else 503s.
        log.error("BOT_API_TOKEN not set — bot API returns 503. Telegram bot is unaffected.")

    httpd = serve()
    log.info(f"Bot API listening on 0.0.0.0:{BOT_API_PORT} (REST /api/v1/* and MCP POST /mcp)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        log.info("Shutting down")
        httpd.server_close()


if __name__ == "__main__":
    main()
