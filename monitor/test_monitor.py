#!/usr/bin/env python3
"""Unit tests for monitor.py alert delivery (Telegram + webhook)."""

import json
import unittest
from unittest.mock import patch

import monitor


def _requests(urlopen):
    return [c.args[0] for c in urlopen.call_args_list]


class WebhookTest(unittest.TestCase):
    def setUp(self):
        p = patch.multiple(monitor, BOT_TOKEN="tok", CHAT_ID="1",
                           ALERT_WEBHOOK_URL="https://hook.example/alert",
                           ALERT_WEBHOOK_SECRET="s3cret")
        p.start()
        self.addCleanup(p.stop)

    @patch("monitor.urllib.request.urlopen")
    def test_posts_plain_text_with_bearer(self, urlopen):
        monitor.send_telegram("✅ <b>Radarr &amp; Plex</b> is back")
        reqs = _requests(urlopen)
        self.assertEqual(len(reqs), 2)
        hook = next(r for r in reqs if r.full_url == "https://hook.example/alert")
        self.assertEqual(hook.get_header("Authorization"), "Bearer s3cret")
        self.assertEqual(hook.get_header("Content-type"), "application/json")
        self.assertEqual(json.loads(hook.data),
                         {"text": "✅ Radarr & Plex is back", "source": "mediastack"})
        hook_call = next(c for c in urlopen.call_args_list if c.args[0] is hook)
        self.assertLessEqual(hook_call.kwargs["timeout"], 5)

    @patch("monitor.urllib.request.urlopen")
    def test_webhook_false_skips_webhook(self, urlopen):
        monitor.send_telegram("▶️ <b>Ready to stream</b>", webhook=False)
        urls = [r.full_url for r in _requests(urlopen)]
        self.assertEqual(len(urls), 1)
        self.assertIn("api.telegram.org", urls[0])

    @patch("monitor.urllib.request.urlopen")
    def test_unset_url_or_secret_does_nothing(self, urlopen):
        for url, secret in (("", "s3cret"), ("https://hook.example/alert", "")):
            urlopen.reset_mock()
            with patch.multiple(monitor, ALERT_WEBHOOK_URL=url, ALERT_WEBHOOK_SECRET=secret):
                monitor.send_telegram("hi")
            self.assertEqual(len(_requests(urlopen)), 1)

    @patch("monitor.urllib.request.urlopen")
    def test_webhook_failure_never_breaks_telegram(self, urlopen):
        def fake(req, timeout):
            if req.full_url.startswith("https://hook.example"):
                raise OSError("boom")
        urlopen.side_effect = fake
        monitor.send_telegram("hi")  # must not raise
        self.assertTrue(any("api.telegram.org" in r.full_url for r in _requests(urlopen)))

    @patch("monitor.urllib.request.urlopen")
    def test_webhook_sent_without_telegram_configured(self, urlopen):
        with patch.multiple(monitor, BOT_TOKEN="", CHAT_ID=""):
            monitor.send_telegram("hi")
        urls = [r.full_url for r in _requests(urlopen)]
        self.assertEqual(urls, ["https://hook.example/alert"])


class MilestoneWebhookTest(unittest.TestCase):
    def test_only_5pct_skips_webhook(self):
        t = {"hash": "h", "progress": 0.06, "name": "Movie", "state": "downloading",
             "total_size": 1, "dlspeed": 1, "eta": 60}
        with patch.object(monitor, "qb_torrents", return_value=[t]), \
             patch.object(monitor, "blocked_files", return_value=[]), \
             patch.object(monitor, "plex_scan"), \
             patch.object(monitor, "send_telegram") as send, \
             patch.dict(monitor.torrents_state, clear=True):
            monitor.check_milestones()
        calls = {c.args[0].split("\n")[0]: c.kwargs.get("webhook", True) for c in send.call_args_list}
        self.assertEqual(calls, {"📥 <b>Download started</b>": True,
                                 "▶️ <b>Ready to stream</b>": False})


if __name__ == "__main__":
    unittest.main()
