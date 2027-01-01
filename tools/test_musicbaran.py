#!/usr/bin/env python3
"""Offline tests for musicbaran parsing and cross-source merging.

Run with: python tools/test_musicbaran.py
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_catalog as bc  # noqa: E402
import musicbaran_source as mb  # noqa: E402

PAD = "<!-- " + ("x" * 2500) + " -->"


def single_html(
    artist: str = "هنرمند تست",
    title: str = "صدای تست",
    mp3: str = "https://dl.example/artist-song.mp3",
) -> str:
    return (
        "<html><head><title>" + title + "</title>"
        '<meta property="og:image" content="https://cdn.example/cover.jpg"></head>'
        "<body><article><section><header class=\"title\"><h2>"
        '<strong>دانلود آهنگ</strong> '
        f'<a href="https://musicbaran1.ir/artists/test-artist/" title="{artist}">{artist}</a> '
        f'به نام <a href="https://musicbaran1.ir/tag/test-song" title="{title}">{title}</a>'
        "</h2><h3>Test Artist – Test Song</h3></header>"
        f'<div class="details"><a href="{mp3}" title="دانلود آهنگ با کیفیت MP3 320">دانلود</a></div>'
        "</section></article>" + PAD + "</body></html>"
    )


def album_html(rows: list[tuple[int, str, str]], album_title: str = "خاطره تست") -> str:
    trs = "".join(
        f'<tr data-count="{pos}" id="track_{pos}"><td>{pos}</td><td>03:00</td>'
        f'<td>{title}</td><td><a href="{url}" title="دانلود آهنگ با کیفیت MP3 320">دانلود</a></td></tr>'
        for pos, title, url in rows
    )
    return (
        "<html><head><title>دانلود آلبوم " + album_title + "</title></head>"
        "<body><article><header class=\"title\"><h2>دانلود آلبوم "
        '<a href="https://musicbaran1.ir/artists/test-artist/" title="هنرمند تست">هنرمند تست</a> '
        f'به نام <a href="https://musicbaran1.ir/tag/test-album" title="{album_title}">{album_title}</a></h2>'
        "<h3>Test Artist – Test Album</h3></header>"
        f'<table class="table_player">{trs}</table>'
        "</article>" + PAD + "</body></html>"
    )


class ParsePageTests(unittest.TestCase):
    def test_modern_single(self) -> None:
        result = mb.parse_page(
            "https://musicbaran1.ir/music/test-song/",
            single_html(),
            fallback_lastmod="2026-01-02T03:04:05+00:00",
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["kind"], "single")
        self.assertEqual(result["title"], "صدای تست")
        self.assertEqual([a["name"] for a in result["artists"]], ["هنرمند تست"])
        self.assertEqual(result["published"], "2026-01-02T03:04:05Z")
        self.assertEqual(result["tracks"][0]["sources"][0]["quality"], "320kbps")

    def test_album_table(self) -> None:
        result = mb.parse_page(
            "https://musicbaran1.ir/music/test-album/",
            album_html(
                [
                    (1, "Track One", "https://dl.example/01.mp3"),
                    (2, "Track Two", "https://dl.example/02.mp3"),
                ]
            ),
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["kind"], "album")
        self.assertEqual(result["title"], "خاطره تست")
        self.assertEqual([t["title"] for t in result["tracks"]], ["Track One", "Track Two"])

    def test_legacy_album_detected_from_multiple_tracks(self) -> None:
        html = (
            "<html><head><title>Test Artist – Test Album</title></head><body><article>"
            '<header class="title"><h2>آلبوم جدید و بسیار زیبای هنرمند تست با نام خاطره تست '
            "با سه کیفیت متفاوت MP3 128دانلود کل آلبوم در یک فایل زیپ Rapidshare</h2>"
            "<h3>Test Artist – Test Album</h3></header>"
            '<div class="details">'
            '<a href="https://dl.example/01%20First%20Track.mp3">01 First Track.mp3</a>'
            '<a href="https://dl.example/02%20Second%20Track.mp3">02 Second Track.mp3</a>'
            "</div></article>" + PAD + "</body></html>"
        )
        result = mb.parse_page("https://musicbaran1.ir/music/legacy-album/", html)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["kind"], "album")
        self.assertEqual(result["title"], "خاطره تست")
        self.assertEqual([a["name"] for a in result["artists"]], ["هنرمند تست"])
        self.assertEqual(len(result["tracks"]), 2)

    def test_video_is_skipped(self) -> None:
        html = (
            "<html><head><title>دانلود موزیک ویدیو تست</title></head><body><article>"
            '<a href="https://dl.example/video.mp4">دانلود</a>'
            "</article>" + PAD + "</body></html>"
        )
        result = mb.parse_page("https://musicbaran1.ir/music/test-video/", html)
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "video")


def base_catalog() -> dict:
    return {
        "artists": {
            "art_bia_a": {"artist_id": "art_bia_a", "name": "هنرمند تست"},
            "art_bia_b": {"artist_id": "art_bia_b", "name": "هنرمند دیگر"},
        },
        "albums": {
            "alb_bia_1": {
                "album_id": "alb_bia_1",
                "title": "خاطره تست",
                "artist_ids": ["art_bia_a"],
            }
        },
        "genres": {},
        "tracks": {
            "trk_bia_1": {
                "track_id": "trk_bia_1",
                "title": "صدای تست",
                "artist_ids": ["art_bia_a"],
                "sources": [{"source_id": "biamusic", "url": "https://bia.example/song.mp3"}],
            },
            "trk_bia_2": {
                "track_id": "trk_bia_2",
                "title": "اولین ترانه",
                "artist_ids": ["art_bia_a"],
                "album_id": "alb_bia_1",
                "album_title": "خاطره تست",
                "created_at": "2020-01-01T00:00:00Z",
                "sources": [{"source_id": "biamusic", "url": "https://bia.example/01.mp3"}],
            },
            "trk_bia_3": {
                "track_id": "trk_bia_3",
                "title": "دومین ترانه",
                "artist_ids": ["art_bia_a"],
                "album_id": "alb_bia_1",
                "album_title": "خاطره تست",
                "created_at": "2020-01-01T00:00:01Z",
                "sources": [{"source_id": "biamusic", "url": "https://bia.example/02.mp3"}],
            },
        },
    }


class MergeTests(unittest.TestCase):
    def test_duplicate_single_appends_source_and_reuses_entry(self) -> None:
        catalog = base_catalog()
        indices = bc.build_musicbaran_indices(catalog)
        parsed = mb.parse_page(
            "https://musicbaran1.ir/music/duplicate/",
            single_html("هنرمند تست", "صدای تست", "https://dl.example/song.mp3"),
        )
        summary = bc.merge_musicbaran_page(parsed, catalog, indices)
        self.assertEqual(summary["new_tracks"], 0)
        self.assertEqual(summary["updated_tracks"], 1)
        self.assertEqual(len(catalog["tracks"]), 3)
        sources = catalog["tracks"]["trk_bia_1"]["sources"]
        self.assertEqual(len(sources), 2)
        self.assertEqual(sources[1]["source_id"], "musicbaran")
        # Idempotent: a second identical page must not add or update anything.
        summary = bc.merge_musicbaran_page(parsed, catalog, indices)
        self.assertEqual(summary["new_tracks"], 0)
        self.assertEqual(summary["updated_tracks"], 0)

    def test_equal_size_album_maps_rows_by_position(self) -> None:
        catalog = base_catalog()
        indices = bc.build_musicbaran_indices(catalog)
        parsed = mb.parse_page(
            "https://musicbaran1.ir/music/test-album/",
            album_html(
                [
                    (1, "First Song", "https://dl.example/01.mp3"),
                    (2, "Second Song", "https://dl.example/02.mp3"),
                ]
            ),
        )
        summary = bc.merge_musicbaran_page(parsed, catalog, indices)
        self.assertEqual(summary["new_tracks"], 0)
        self.assertEqual(summary["updated_tracks"], 2)
        self.assertEqual(summary["albums"], 0)
        self.assertEqual(len(catalog["tracks"]), 3)
        self.assertEqual(catalog["tracks"]["trk_bia_2"]["title"], "اولین ترانه")
        self.assertEqual(catalog["tracks"]["trk_bia_3"]["sources"][-1]["source_id"], "musicbaran")

    def test_new_album_and_artist_use_mbr_ids(self) -> None:
        catalog = base_catalog()
        indices = bc.build_musicbaran_indices(catalog)
        parsed = mb.parse_page(
            "https://musicbaran1.ir/music/new-song/",
            single_html("خواننده تازه", "ترانه تازه", "https://dl.example/new.mp3"),
        )
        summary = bc.merge_musicbaran_page(parsed, catalog, indices)
        self.assertEqual(summary["new_tracks"], 1)
        new_track = [t for t in catalog["tracks"].values() if t.get("track_id", "").startswith("trk_mbr_")]
        self.assertEqual(len(new_track), 1)
        self.assertEqual(new_track[0]["sources"][0]["source_id"], "musicbaran")
        self.assertTrue(any(aid.startswith("art_mbr_") for aid in catalog["artists"]))


class SlugCacheTests(unittest.TestCase):
    def test_compact_cache_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            cache = {
                "version": mb.SLUG_CACHE_VERSION,
                "updated_at": "2026-01-01T00:00:00Z",
                "sitemaps": {"https://musicbaran1.ir/music-sitemap1.xml": 1},
                "entries": {"a": "2026-01-01T00:00:00+00:00", "b": ""},
            }
            mb.save_slug_cache(out, cache)
            raw = json.loads((out / mb.SLUG_CACHE_NAME).read_text(encoding="utf-8"))
            self.assertEqual(raw["entries"]["a"], "2026-01-01T00:00:00+00:00")
            loaded = mb.load_slug_cache(out)
            self.assertEqual(loaded["entries"], cache["entries"])
            self.assertEqual(loaded["sitemaps"], cache["sitemaps"])
            self.assertEqual(loaded["updated_at"], cache["updated_at"])

    def test_legacy_dict_entries_are_normalized(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            legacy = {
                "version": mb.SLUG_CACHE_VERSION,
                "updated_at": "2025-01-01T00:00:00Z",
                "sitemaps": {},
                "entries": {
                    "old-song": {"lastmod": "2025-01-01T00:00:00Z", "title": "x"},
                    "plain": "2025-02-02T00:00:00Z",
                },
            }
            (out / mb.SLUG_CACHE_NAME).write_text(json.dumps(legacy), encoding="utf-8")
            loaded = mb.load_slug_cache(out)
            self.assertEqual(
                loaded["entries"],
                {"old-song": "2025-01-01T00:00:00Z", "plain": "2025-02-02T00:00:00Z"},
            )

    def test_refresh_fetches_all_first_then_only_new_and_newest(self) -> None:
        index = (
            "<sitemapindex>"
            "<sitemap><loc>https://musicbaran1.ir/music-sitemap1.xml</loc></sitemap>"
            "<sitemap><loc>https://musicbaran1.ir/music-sitemap2.xml</loc></sitemap>"
            "</sitemapindex>"
        )
        latest_index = index[:-len("</sitemapindex>")] + (
            "<sitemap><loc>https://musicbaran1.ir/music-sitemap10.xml</loc></sitemap>"
            "</sitemapindex>"
        )
        calls: list[str] = []
        current_index = index

        def sitemap(number: int, slug: str, lastmod: str) -> str:
            return (
                "<urlset><url>"
                f"<loc>https://musicbaran1.ir/music/{slug}/</loc>"
                f"<lastmod>{lastmod}</lastmod>"
                "</url></urlset>"
            )

        def fake_fetch(url: str) -> str:
            calls.append(url)
            if url.endswith("sitemap.xml"):
                return current_index
            number = int(url.rsplit("music-sitemap", 1)[1].split(".")[0])
            return sitemap(number, f"song-{number}", "2026-01-01T00:00:00+00:00")

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            logs: list[str] = []
            first = mb.refresh_slugs(out, fake_fetch, lambda _url: True, logs.append)
            self.assertEqual([e["slug"] for e in first], ["song-1", "song-2"])
            self.assertEqual(
                calls,
                [
                    mb.SITEMAP_INDEX,
                    "https://musicbaran1.ir/music-sitemap1.xml",
                    "https://musicbaran1.ir/music-sitemap2.xml",
                ],
            )
            calls.clear()
            current_index = latest_index
            second = mb.refresh_slugs(out, fake_fetch, lambda _url: True, logs.append)
            self.assertEqual(
                calls,
                [mb.SITEMAP_INDEX, "https://musicbaran1.ir/music-sitemap10.xml"],
            )
            self.assertEqual([e["slug"] for e in second], ["song-1", "song-10", "song-2"])
            calls.clear()
            third = mb.refresh_slugs(out, fake_fetch, lambda _url: True, logs.append)
            self.assertEqual(
                calls,
                [mb.SITEMAP_INDEX, "https://musicbaran1.ir/music-sitemap10.xml"],
            )
            self.assertEqual(len(third), 3)
            self.assertEqual(len(mb.load_slug_cache(out)["entries"]), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
