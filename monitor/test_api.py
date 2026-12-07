#!/usr/bin/env python3
"""Unit tests for the authenticated bot HTTP/MCP API."""

import http.client
import json
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import api


TOKEN = "test-token-not-a-secret-0123456789abcdef"


class ApiDispatchTests(unittest.TestCase):
    def setUp(self):
        api.BOT_API_TOKEN = TOKEN
        api._rate.clear()
        self.auth = {"Authorization": f"Bearer {TOKEN}"}

    def tearDown(self):
        api.BOT_API_TOKEN = ""
        api._rate.clear()

    def test_health_does_not_require_auth(self):
        status, body = api.dispatch("GET", "/health", "", None, {}, "1.1.1.1")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertTrue(body["authConfigured"])
        self.assertEqual(body["service"], "mediastack-bot-api")

    def test_missing_token_is_unauthorized(self):
        status, body = api.dispatch("GET", "/api/v1/search", "q=Dune", None, {}, "1.1.1.1")
        self.assertEqual(status, 401)
        self.assertFalse(body["ok"])

    def test_wrong_token_is_unauthorized(self):
        headers = {"Authorization": "Bearer wrong"}
        status, body = api.dispatch("GET", "/api/v1/search", "q=Dune", None, headers, "1.1.1.1")
        self.assertEqual(status, 401)
        self.assertFalse(body["ok"])

    def test_x_api_key_header_works(self):
        headers = {"X-Api-Key": TOKEN}
        with patch("api.handle_search", return_value={"ok": True, "results": []}):
            status, body = api.dispatch("GET", "/api/v1/search", "q=Dune", None, headers, "1.1.1.1")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])

    def test_empty_server_token_disables_api(self):
        api.BOT_API_TOKEN = ""
        status, body = api.dispatch("GET", "/api/v1/search", "q=Dune", None, self.auth, "1.1.1.1")
        self.assertEqual(status, 503)
        self.assertIn("BOT_API_TOKEN", body["error"])

    @patch("media.search_media")
    def test_search_endpoint(self, search_media):
        search_media.return_value = {
            "ok": True,
            "results": [{"type": "movie", "title": "Dune", "year": 2021, "tmdbId": 438631}],
        }
        status, body = api.dispatch("GET", "/api/v1/search", "q=Dune&type=movie", None, self.auth, "1.1.1.1")
        self.assertEqual(status, 200)
        self.assertEqual(body["results"][0]["tmdbId"], 438631)
        search_media.assert_called_once_with(query="Dune", media_type="movie", limit=8)

    @patch("media.request_media")
    def test_request_endpoint(self, request_media):
        request_media.return_value = {"ok": True, "message": "Added and searching: Dune (2021)"}
        body_in = {"type": "movie", "tmdbId": 438631}
        status, body = api.dispatch("POST", "/api/v1/request", "", body_in, self.auth, "1.1.1.1")
        self.assertEqual(status, 200)
        request_media.assert_called_once_with(
            media_type="movie", tmdb_id=438631, tvdb_id=None, seasons=None,
        )
        self.assertTrue(body["ok"])

    @patch("media.request_media")
    def test_request_show_with_seasons(self, request_media):
        request_media.return_value = {"ok": True, "seasonsRequested": [1]}
        body_in = {"type": "show", "tvdbId": 81189, "seasons": [1]}
        status, body = api.dispatch("POST", "/request", "", body_in, self.auth, "1.1.1.1")
        self.assertEqual(status, 200)
        request_media.assert_called_once_with(
            media_type="show", tmdb_id=None, tvdb_id=81189, seasons=[1],
        )

    @patch("media.get_request_status")
    def test_status_endpoint(self, get_status):
        get_status.return_value = {"ok": True, "state": "downloading"}
        status, body = api.dispatch(
            "GET", "/api/v1/status", "type=movie&tmdbId=438631", None, self.auth, "1.1.1.1",
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["state"], "downloading")
        get_status.assert_called_once_with(media_type="movie", tmdb_id="438631", tvdb_id=None)

    @patch("media.list_downloads")
    def test_downloads_endpoint(self, list_downloads):
        list_downloads.return_value = {"ok": True, "count": 0, "downloads": []}
        status, body = api.dispatch("GET", "/api/v1/downloads", "", None, self.auth, "1.1.1.1")
        self.assertEqual(status, 200)
        self.assertEqual(body["count"], 0)

    @patch("media.delete_media")
    def test_delete_endpoint(self, delete_media):
        delete_media.return_value = {"ok": True, "preview": True, "confirm": "abc"}
        body_in = {"type": "show", "tvdbId": 81189, "seasons": [1]}
        status, body = api.dispatch("POST", "/api/v1/delete", "", body_in, self.auth, "1.1.1.1")
        self.assertEqual(status, 200)
        delete_media.assert_called_once_with(
            media_type="show", tmdb_id=None, tvdb_id=81189, seasons=[1], confirm=None,
        )

    def test_delete_requires_post(self):
        status, _ = api.dispatch("GET", "/api/v1/delete", "", None, self.auth, "1.1.1.1")
        self.assertEqual(status, 405)

    @patch("media.delete_media", return_value={"ok": True, "deleted": True})
    def test_mcp_delete_tool(self, delete_media):
        status, body = api.dispatch(
            "POST", "/mcp", "",
            {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
             "params": {"name": "delete_media",
                        "arguments": {"type": "movie", "tmdbId": 157336, "confirm": "abc"}}},
            self.auth, "1.1.1.1",
        )
        self.assertEqual(status, 200)
        delete_media.assert_called_once_with(
            media_type="movie", tmdb_id=157336, tvdb_id=None, seasons=None, confirm="abc",
        )

    def test_unknown_path_404(self):
        status, body = api.dispatch("GET", "/nope", "", None, self.auth, "1.1.1.1")
        self.assertEqual(status, 404)

    def test_mcp_initialize_and_tools_list(self):
        status, body = api.dispatch(
            "POST", "/mcp", "",
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            self.auth, "1.1.1.1",
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["result"]["serverInfo"]["name"], "mediastack")
        self.assertIn("tools", body["result"]["capabilities"])

        status, body = api.dispatch(
            "POST", "/mcp", "",
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            self.auth, "1.1.1.1",
        )
        names = {t["name"] for t in body["result"]["tools"]}
        self.assertEqual(names, {"search_media", "request_media", "get_request_status", "delete_media"})

    @patch("media.search_media")
    def test_mcp_tools_call_search(self, search_media):
        search_media.return_value = {"ok": True, "results": [{"title": "Dune", "tmdbId": 438631}]}
        status, body = api.dispatch(
            "POST", "/mcp", "",
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "search_media",
                    "arguments": {"query": "Dune", "type": "movie"},
                },
            },
            self.auth, "1.1.1.1",
        )
        self.assertEqual(status, 200)
        self.assertFalse(body["result"]["isError"])
        payload = json.loads(body["result"]["content"][0]["text"])
        self.assertEqual(payload["results"][0]["tmdbId"], 438631)

    def test_mcp_requires_auth(self):
        status, body = api.dispatch(
            "POST", "/mcp", "",
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            {}, "1.1.1.1",
        )
        self.assertEqual(status, 401)

    def test_rate_limit(self):
        original = api.RATE_LIMIT
        api.RATE_LIMIT = 2
        try:
            with patch("api.handle_search", return_value={"ok": True, "results": []}):
                s1, _ = api.dispatch("GET", "/api/v1/search", "q=a", None, self.auth, "9.9.9.9")
                s2, _ = api.dispatch("GET", "/api/v1/search", "q=b", None, self.auth, "9.9.9.9")
                s3, body = api.dispatch("GET", "/api/v1/search", "q=c", None, self.auth, "9.9.9.9")
        finally:
            api.RATE_LIMIT = original
        self.assertEqual(s1, 200)
        self.assertEqual(s2, 200)
        self.assertEqual(s3, 429)
        self.assertFalse(body["ok"])

    def test_rate_limit_applies_to_bad_tokens(self):
        original = api.RATE_LIMIT
        api.RATE_LIMIT = 2
        bad = {"Authorization": "Bearer wrong"}
        try:
            codes = [api.dispatch("GET", "/api/v1/search", "q=a", None, bad, "8.8.8.8")[0]
                     for _ in range(3)]
        finally:
            api.RATE_LIMIT = original
        self.assertEqual(codes, [401, 401, 429])


class TokenHelperTests(unittest.TestCase):
    def test_empty_provided_never_matches(self):
        api.BOT_API_TOKEN = TOKEN
        self.assertFalse(api.token_matches(""))
        self.assertFalse(api.token_matches(None))
        api.BOT_API_TOKEN = ""


class HttpServerTests(unittest.TestCase):
    def setUp(self):
        api._rate.clear()
        self.httpd = api.serve(token=TOKEN, port=0)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        api.BOT_API_TOKEN = ""
        api._rate.clear()

    def _conn(self):
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)

    def test_serve_does_not_change_module_port(self):
        self.assertNotEqual(api.BOT_API_PORT, 0)

    def test_head_health_has_no_body_and_keepalive_works(self):
        c = self._conn()
        c.request("HEAD", "/health")
        r = c.getresponse()
        self.assertEqual(r.status, 200)
        self.assertEqual(r.read(), b"")
        c.request("GET", "/health")
        r = c.getresponse()
        self.assertEqual(r.status, 200)
        self.assertTrue(json.loads(r.read())["ok"])
        c.close()

    def test_bad_content_length_is_400(self):
        c = self._conn()
        c.putrequest("POST", "/api/v1/request")
        c.putheader("Content-Length", "abc")
        c.endheaders()
        r = c.getresponse()
        self.assertEqual(r.status, 400)
        self.assertIn("Content-Length", json.loads(r.read())["error"])
        c.close()

    def test_too_large_body_closes_connection(self):
        c = self._conn()
        c.request("POST", "/api/v1/request", body=b"x" * (api.MAX_BODY + 1),
                  headers={"Content-Type": "application/json"})
        r = c.getresponse()
        self.assertEqual(r.status, 413)
        self.assertEqual(r.getheader("Connection"), "close")
        r.read()
        c.close()

    def _url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def test_health_and_auth_over_http(self):
        raw = urlopen(self._url("/health"), timeout=2).read()
        body = json.loads(raw)
        self.assertTrue(body["ok"])
        self.assertTrue(body["authConfigured"])

        try:
            urlopen(self._url("/api/v1/downloads"), timeout=2)
            self.fail("expected 401")
        except HTTPError as e:
            self.assertEqual(e.code, 401)

        req = Request(
            self._url("/api/v1/downloads"),
            headers={"Authorization": f"Bearer {TOKEN}"},
        )
        with patch("media.list_downloads", return_value={"ok": True, "count": 0, "downloads": []}):
            body = json.loads(urlopen(req, timeout=2).read())
        self.assertEqual(body["count"], 0)



class StartTests(unittest.TestCase):
    def test_exits_when_any_child_exits(self):
        import os
        import sys
        import tempfile
        import time
        import start

        d = tempfile.mkdtemp()
        quick = os.path.join(d, "quick.py")
        slow = os.path.join(d, "slow.py")
        open(quick, "w").write("raise SystemExit(3)\n")
        open(slow, "w").write("import time\ntime.sleep(60)\n")
        t0 = time.time()
        rc = start.main(scripts=(slow, quick), poll=0.1)
        self.assertEqual(rc, 1)
        self.assertLess(time.time() - t0, 10)


if __name__ == "__main__":
    unittest.main()
