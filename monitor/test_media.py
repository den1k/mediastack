#!/usr/bin/env python3
"""Unit tests for shared Radarr/Sonarr request helpers."""

import unittest
from unittest.mock import patch

import media


INTERSTELLAR = {
    "title": "Interstellar",
    "year": 2014,
    "tmdbId": 157336,
    "imdbId": "tt0816692",
    "overview": "A team of explorers travel through a wormhole in space.",
    "remotePoster": "https://example.com/interstellar.jpg",
    "status": "released",
    "hasFile": False,
}

BREAKING_BAD = {
    "title": "Breaking Bad",
    "year": 2008,
    "tvdbId": 81189,
    "imdbId": "tt0903747",
    "network": "AMC",
    "overview": "A high school chemistry teacher turned meth cook.",
    "remotePoster": "https://example.com/bb.jpg",
    "status": "ended",
    "seasons": [
        {"seasonNumber": 0, "monitored": False, "statistics": {}},
        {"seasonNumber": 1, "monitored": False, "statistics": {"totalEpisodeCount": 7, "episodeFileCount": 0, "percentOfEpisodes": 0}},
        {"seasonNumber": 2, "monitored": False, "statistics": {"totalEpisodeCount": 13, "episodeFileCount": 0, "percentOfEpisodes": 0}},
    ],
}


class SearchAndAddTests(unittest.TestCase):
    @patch("media.radarr_get")
    def test_search_movies_encodes_query(self, radarr_get):
        radarr_get.return_value = [INTERSTELLAR]
        results = media.search_movies("Interstellar")
        radarr_get.assert_called_once_with("movie/lookup?term=Interstellar")
        self.assertEqual(results[0]["tmdbId"], 157336)

    @patch("media.radarr_post")
    @patch("media.search_movies")
    @patch("media.radarr_get")
    def test_add_movie_searches_immediately(self, radarr_get, search_movies, radarr_post):
        radarr_get.side_effect = [
            [{"path": "/movies"}],
            [{"id": 4}],
            [],
        ]
        search_movies.return_value = [INTERSTELLAR.copy()]
        radarr_post.return_value = {"id": 10, **INTERSTELLAR}

        ok, msg = media.add_movie(157336, "Interstellar", 2014)

        self.assertTrue(ok)
        self.assertIn("Added and searching", msg)
        posted = radarr_post.call_args[0][1]
        self.assertEqual(posted["qualityProfileId"], 4)
        self.assertEqual(posted["rootFolderPath"], "/movies")
        self.assertTrue(posted["monitored"])
        self.assertEqual(posted["addOptions"], {"searchForMovie": True})

    @patch("media.radarr_get")
    def test_add_movie_already_in_library(self, radarr_get):
        radarr_get.side_effect = [
            [{"path": "/movies"}],
            [{"id": 4}],
            [INTERSTELLAR],
        ]
        ok, msg = media.add_movie(157336, "Interstellar", 2014)
        self.assertFalse(ok)
        self.assertTrue(msg.startswith("Already in library"))

    @patch("media.radarr_get")
    def test_add_movie_no_root_folder(self, radarr_get):
        radarr_get.return_value = []
        ok, msg = media.add_movie(157336, "Interstellar", 2014)
        self.assertFalse(ok)
        self.assertEqual(msg, "No root folder configured in Radarr")

    @patch("media.sonarr_post")
    @patch("media.sonarr_get")
    def test_add_show_unmonitors_all_seasons(self, sonarr_get, sonarr_post):
        lookup = BREAKING_BAD.copy()
        lookup["seasons"] = [dict(s) for s in BREAKING_BAD["seasons"]]
        sonarr_get.side_effect = [
            [{"path": "/tv"}],
            [{"id": 4}],
            [],
        ]
        sonarr_post.return_value = {"id": 42, **lookup}

        result, status = media.add_show(81189, lookup)

        self.assertEqual(status, "added")
        self.assertEqual(result["id"], 42)
        posted = sonarr_post.call_args[0][1]
        self.assertEqual(posted["addOptions"], {"monitor": "none"})
        self.assertTrue(all(not s["monitored"] for s in posted["seasons"]))

    @patch("media.sonarr_get")
    def test_add_show_already_exists(self, sonarr_get):
        existing = {"id": 42, "tvdbId": 81189, "title": "Breaking Bad"}
        sonarr_get.side_effect = [
            [{"path": "/tv"}],
            [{"id": 4}],
            [existing],
        ]
        result, status = media.add_show(81189, BREAKING_BAD.copy())
        self.assertEqual(status, "already_exists")
        self.assertEqual(result["id"], 42)

    @patch("media.sonarr_post")
    @patch("media.sonarr_put")
    @patch("media.sonarr_get")
    def test_monitor_season_restores_series_monitored(self, sonarr_get, sonarr_put, sonarr_post):
        series = {
            "id": 42,
            "monitored": False,
            "seasons": [
                {"seasonNumber": 1, "monitored": False},
                {"seasonNumber": 2, "monitored": False},
            ],
        }
        sonarr_get.return_value = series

        self.assertTrue(media.monitor_season(42, 1))
        updated = sonarr_put.call_args[0][1]
        self.assertTrue(updated["monitored"])
        self.assertTrue(updated["seasons"][0]["monitored"])
        self.assertFalse(updated["seasons"][1]["monitored"])
        sonarr_post.assert_called_once_with("command", {
            "name": "SeasonSearch",
            "seriesId": 42,
            "seasonNumber": 1,
        })

    def test_get_season_info_skips_specials(self):
        seasons = media.get_season_info(BREAKING_BAD)
        self.assertEqual([s["number"] for s in seasons], [1, 2])
        self.assertEqual(seasons[0]["total_eps"], 7)

    @patch("media.library_show_ids", return_value=set())
    @patch("media.library_movie_ids", return_value={157336})
    @patch("media.lookup_shows", return_value=[])
    @patch("media.lookup_movies", return_value=[INTERSTELLAR])
    def test_search_media_marks_in_library(self, *_mocks):
        out = media.search_media("Interstellar", media_type="movie")
        self.assertTrue(out["ok"])
        self.assertEqual(out["results"][0]["tmdbId"], 157336)
        self.assertTrue(out["results"][0]["inLibrary"])
        self.assertEqual(out["results"][0]["type"], "movie")

    def test_search_media_rejects_empty_query(self):
        out = media.search_media("  ")
        self.assertFalse(out["ok"])

    @patch("media.add_movie", return_value=(True, "Added and searching: Interstellar (2014)"))
    @patch("media.lookup_movies", return_value=[INTERSTELLAR])
    def test_request_movie(self, lookup_movies, add_movie):
        out = media.request_movie(157336)
        self.assertTrue(out["ok"])
        self.assertFalse(out["alreadyExists"])
        lookup_movies.assert_called_once_with("tmdb:157336")
        add_movie.assert_called_once_with(157336, "Interstellar", 2014)

    @patch("media.add_movie", return_value=(False, "Already in library: Interstellar"))
    @patch("media.lookup_movies", return_value=[INTERSTELLAR])
    def test_request_movie_already_exists_is_ok(self, *_mocks):
        out = media.request_movie(157336)
        self.assertTrue(out["ok"])
        self.assertTrue(out["alreadyExists"])

    @patch("media.wait_for_series_refresh", return_value=True)
    @patch("media.monitor_season", return_value=True)
    @patch("media.sonarr_get")
    @patch("media.add_show")
    @patch("media.lookup_shows", return_value=[BREAKING_BAD])
    def test_request_show_monitors_requested_seasons(self, _search, add_show, sonarr_get, monitor_season, wait):
        added = {"id": 42, **BREAKING_BAD}
        add_show.return_value = (added, "added")
        sonarr_get.return_value = added

        out = media.request_show(81189, seasons=[1])

        self.assertTrue(out["ok"])
        self.assertEqual(out["seasonsRequested"], [1])
        monitor_season.assert_called_once_with(42, 1)
        wait.assert_called_once_with(42)
        self.assertIn("Searching seasons: 1", out["message"])

    @patch("media.monitor_season")
    @patch("media.sonarr_get")
    @patch("media.add_show")
    @patch("media.lookup_shows", return_value=[BREAKING_BAD])
    def test_request_show_without_seasons_does_not_download(self, _search, add_show, sonarr_get, monitor_season):
        added = {"id": 42, **BREAKING_BAD}
        add_show.return_value = (added, "added")
        sonarr_get.return_value = added

        out = media.request_show(81189)

        monitor_season.assert_not_called()
        self.assertEqual(out["seasonsRequested"], [])
        self.assertIn("no seasons downloading yet", out["message"])
        self.assertEqual(len(out["seasons"]), 2)

    @patch("media.qb_torrents")
    def test_list_downloads_filters_active(self, qb_torrents):
        qb_torrents.return_value = [
            {"name": "Interstellar", "state": "downloading", "progress": 0.42,
             "total_size": 1024, "dlspeed": 100, "eta": 30, "category": "radarr", "hash": "abc"},
            {"name": "Done", "state": "uploading", "progress": 1, "total_size": 1,
             "dlspeed": 0, "eta": 0, "category": "radarr", "hash": "def"},
        ]
        out = media.list_downloads()
        self.assertEqual(out["count"], 1)
        self.assertEqual(out["downloads"][0]["progress"], 42.0)

    @patch("media.radarr_get")
    def test_movie_status_not_requested(self, radarr_get):
        radarr_get.return_value = []
        out = media.get_movie_status(157336)
        self.assertEqual(out["state"], "not_requested")

    @patch("media._match_torrents", return_value=[])
    @patch("media._queue_records", return_value=[])
    @patch("media.radarr_get")
    def test_movie_status_available(self, radarr_get, *_mocks):
        radarr_get.return_value = [{**INTERSTELLAR, "hasFile": True, "monitored": True}]
        out = media.get_movie_status(157336)
        self.assertEqual(out["state"], "available")

    @patch("media.lookup_movies", return_value=None)
    def test_request_movie_radarr_down_is_not_not_found(self, _lookup):
        out = media.request_movie(157336)
        self.assertFalse(out["ok"])
        self.assertIn("Radarr unavailable", out["error"])

    @patch("media.lookup_shows", return_value=None)
    def test_request_show_sonarr_down_is_not_not_found(self, _lookup):
        out = media.request_show(81189)
        self.assertFalse(out["ok"])
        self.assertIn("Sonarr unavailable", out["error"])

    @patch("media.lookup_shows", return_value=None)
    @patch("media.lookup_movies", return_value=None)
    def test_search_media_reports_outage(self, *_mocks):
        out = media.search_media("Dune")
        self.assertFalse(out["ok"])
        self.assertIn("Radarr and Sonarr unavailable", out["error"])

    @patch("media.qb_torrents")
    def test_match_torrents_by_download_id(self, qb_torrents):
        qb_torrents.return_value = [
            {"name": "The.Bear.S01.1080p.WEB", "state": "downloading", "hash": "abc123"},
            {"name": "", "state": "metaDL", "hash": "fff000"},
            {"name": "Pickup.Artist.2020", "state": "downloading", "hash": "999999"},
        ]
        out = media._match_torrents([{"downloadId": "ABC123"}])
        self.assertEqual([t["name"] for t in out], ["The.Bear.S01.1080p.WEB"])
        self.assertEqual(media._match_torrents([]), [])
        qb_torrents.reset_mock()
        media._match_torrents([{"downloadId": None}])
        qb_torrents.assert_not_called()

    def _show(self, have):
        return {
            "id": 42, "title": "The Bear", "tvdbId": 403245, "year": 2022,
            "seasons": [{"seasonNumber": 1, "monitored": True,
                         "statistics": {"totalEpisodeCount": 8, "episodeFileCount": have}}],
        }

    @patch("media._match_torrents", return_value=[])
    @patch("media._queue_records", return_value=[])
    @patch("media.sonarr_get")
    def test_show_status_searching_when_queue_empty(self, sonarr_get, *_mocks):
        sonarr_get.return_value = [self._show(0)]
        self.assertEqual(media.get_show_status(403245)["state"], "searching")

    @patch("media._match_torrents", return_value=[])
    @patch("media._queue_records", return_value=[{"seriesId": 42, "downloadId": "ABC"}])
    @patch("media.sonarr_get")
    def test_show_status_downloading_when_queued(self, sonarr_get, *_mocks):
        sonarr_get.return_value = [self._show(3)]
        self.assertEqual(media.get_show_status(403245)["state"], "downloading")

    @patch("media._match_torrents", return_value=[])
    @patch("media._queue_records", return_value=[])
    @patch("media.sonarr_get")
    def test_show_status_available_when_complete(self, sonarr_get, *_mocks):
        sonarr_get.return_value = [self._show(8)]
        self.assertEqual(media.get_show_status(403245)["state"], "available")


    def test_summarize_show_lookup_includes_season_numbers(self):
        lookup = {**BREAKING_BAD, "seasons": [
            {"seasonNumber": 0, "monitored": False},
            {"seasonNumber": 1, "monitored": False, "statistics": None},
            {"seasonNumber": 2, "monitored": False},
        ]}
        out = media.summarize_show(lookup)
        self.assertEqual(out["seasons"], [{"number": 1}, {"number": 2}])


    @patch("media.time.sleep")
    @patch("media.sonarr_get")
    def test_wait_for_series_refresh_waits_until_done(self, sonarr_get, sleep):
        running = [{"name": "RefreshSeries", "status": "started", "body": {"seriesIds": [42]}}]
        done = [{"name": "RefreshSeries", "status": "completed", "body": {"seriesIds": [42]}}]
        other = [{"name": "RefreshSeries", "status": "started", "body": {"seriesIds": [7]}}]
        sonarr_get.side_effect = [[], other + running, other + done]
        self.assertTrue(media.wait_for_series_refresh(42, timeout=60, poll=0))
        self.assertEqual(sonarr_get.call_count, 3)

    @patch("media.sonarr_get", return_value=[])
    def test_wait_for_series_refresh_times_out(self, _get):
        self.assertFalse(media.wait_for_series_refresh(42, timeout=0, poll=0))

    @patch("media.wait_for_series_refresh")
    @patch("media.monitor_season", return_value=True)
    @patch("media.sonarr_get")
    @patch("media.add_show")
    @patch("media.lookup_shows", return_value=[BREAKING_BAD])
    def test_request_existing_show_does_not_wait(self, _search, add_show, sonarr_get, _mon, wait):
        existing = {"id": 42, **BREAKING_BAD}
        add_show.return_value = (existing, "already_exists")
        sonarr_get.return_value = existing
        media.request_show(81189, seasons=[1])
        wait.assert_not_called()


if __name__ == "__main__":
    unittest.main()
