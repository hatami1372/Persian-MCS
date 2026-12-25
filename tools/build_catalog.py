#!/usr/bin/env python3
"""Build the Persian Music Cloud catalog from biamusic.ir.

Safety rails:
- PERMISSION.md must record a real permission grant or the script exits.
- robots.txt is fetched and respected for every URL.
- Sequential requests only, with a configurable delay and a custom User-Agent.
- Incremental: catalog/state.json remembers processed post slugs, so runs only
  fetch pages that are new or previously failed.
- Only public HTTPS JSON-LD data and public audio URLs are collected.

Catalog structure:
- Single-track posts become standalone tracks.
- MusicAlbum posts (e.g. /album/...) become one album plus one track per
  MusicRecording item, linked by ``album_id``.
- MusicPlaylist posts (e.g. /playlist/...) are skipped: the app does not import
  remote playlists yet, and their tracks are a curated list rather than an
  album.
- Output is split automatically into multiple documents when needed. Each
  document stays within the 10 MiB app limit, the index lists all documents,
  and the total is limited to 70,000 tracks and 100 documents.

Output: catalog/catalog.json (and catalog-2.json, ... when split),
catalog/index.json, catalog/state.json
"""
from __future__ import annotations

import argparse
import hashlib
import html as html_lib
import json
import os
import re
import sys
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib import robotparser
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "catalog"
STATE_PATH = OUT / "state.json"
SITE = "https://biamusic.ir"
API_POSTS = SITE + "/wp-json/wp/v2/posts"
USER_AGENT = os.environ.get(
    "CRAWLER_USER_AGENT",
    "PersianMusicCloudCatalog/1.0 (respectful crawler; contact recorded in repo)",
)
REQUEST_DELAY = float(os.environ.get("CRAWL_DELAY", "0.6"))
REQUEST_TIMEOUT = 25.0
MAX_RETRIES = 2
MAX_HTML_BYTES = 2 * 1024 * 1024
MAX_JSON_BYTES = 16 * 1024 * 1024
MAX_LIST_PAGES = 400
MAX_TRACKS = 70000
MAX_CATALOG_DOCUMENTS = 100
MAX_CATALOG_BYTES = 10 * 1024 * 1024
STATE_VERSION = 2
KNOWN_KBPS = {64, 96, 112, 128, 192, 256, 320}
SOURCE_ID = "biamusic"

LD_JSON_RE = re.compile(
    r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>",
    re.DOTALL | re.IGNORECASE,
)
LYRICS_BLOCK_RE = re.compile(
    r'<div[^>]*class="[^"]*\bv6-lyr-body\b[^"]*"[^>]*>(.*?)</div>',
    re.DOTALL | re.IGNORECASE,
)
ARTIST_SLUG_RE = re.compile(r"/artist/([^/]+)/?")
DURATION_RE = re.compile(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$")

_SECTION_NAMES = ("artists", "albums", "genres", "tracks")
_SECTION_CLOSE_SIZE = len(b"\n  ]")
_DOC_FIXED_SIZE = (
    len(b'{\n  "schema_version": 1,\n')
    + 3 * len(b",\n")
    + len(b"\n}\n")
)


def log(message: str) -> None:
    print(message, flush=True)


def check_permission() -> None:
    path = ROOT / "PERMISSION.md"
    if not path.exists():
        sys.exit("PERMISSION.md is missing; fill it in before crawling.")
    text = path.read_text(encoding="utf-8")
    if "permission: granted" not in text.lower():
        sys.exit("PERMISSION.md has no 'Permission: granted' line; refusing to crawl.")
    grantor = re.search(r"granted by:\s*(\S.*)", text, re.IGNORECASE)
    if not grantor or "TODO" in grantor.group(1):
        sys.exit("PERMISSION.md 'Granted by' is not filled in; refusing to crawl.")


def load_robots() -> robotparser.RobotFileParser | None:
    try:
        parser = robotparser.RobotFileParser()
        parser.set_url(SITE + "/robots.txt")
        parser.read()
        return parser
    except Exception as error:  # noqa: BLE001
        log(f"warning: could not read robots.txt ({error}); assuming allowed")
        return None


def robots_allows(parser: robotparser.RobotFileParser | None, url: str) -> bool:
    return parser is None or parser.can_fetch(USER_AGENT, url)


def fetch(url: str, accept: str = "application/json") -> bytes:
    limit = MAX_HTML_BYTES if accept == "text/html" else MAX_JSON_BYTES
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    last_error: Exception | None = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                data = response.read(limit + 1)
            if len(data) > limit:
                raise ValueError(f"response larger than {limit} bytes")
            return data
        except Exception as error:  # noqa: BLE001
            last_error = error
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"fetch failed after {MAX_RETRIES + 1} attempts: {last_error}")


def stable_id(prefix: str, slug: str) -> str:
    digest = hashlib.sha256(slug.encode("utf-8")).hexdigest()[:20]
    return f"{prefix}bia_{digest}"


def quality_label(name: object, url: str) -> str | None:
    for source in (str(name or ""), url):
        for match in re.finditer(r"\((\d{2,3})\)|[—–-]\s*(\d{2,3})\b|\b(\d{2,3})\s*kbps", source):
            value = next(group for group in match.groups() if group)
            if int(value) in KNOWN_KBPS:
                return f"{value}kbps"
    return None


def audio_objects(node: dict) -> list:
    raw = node.get("audio")
    if raw is None:
        return []
    return raw if isinstance(raw, list) else [raw]


def duration_seconds(node: dict) -> int:
    for audio in audio_objects(node):
        if not isinstance(audio, dict):
            continue
        raw = str(audio.get("duration") or "").strip()
        match = DURATION_RE.match(raw)
        if match:
            hours, minutes, seconds = (int(group or 0) for group in match.groups())
            return hours * 3600 + minutes * 60 + seconds
    return 0


def _node_types(node: dict) -> set[str]:
    raw = node.get("@type")
    if isinstance(raw, list):
        return {str(item) for item in raw}
    if raw:
        return {str(raw)}
    return set()


def lyrics_from_html(page_html: str) -> str | None:
    """Extract the public lyrics block when the post page includes one."""
    match = LYRICS_BLOCK_RE.search(page_html)
    if match is None:
        return None
    body = match.group(1)
    body = re.sub(r"<br\s*/?>|</p\s*>", "\n", body, flags=re.IGNORECASE)
    body = re.sub(r"<[^>]+>", "", body)
    body = html_lib.unescape(body)
    lines = [
        re.sub(r"\s+", " ", line).strip()
        for line in body.splitlines()
    ]
    text = "\n".join(line for line in lines if line)
    return text or None


def music_documents(html: str) -> tuple[list[dict], list[dict], list[dict]]:
    """Return (albums, singles, playlists) found in JSON-LD blocks.

    MusicRecording nodes nested inside a MusicAlbum/MusicPlaylist are not
    returned as standalone singles.
    """
    albums: list[dict] = []
    singles: list[dict] = []
    playlists: list[dict] = []
    seen_albums: set[str] = set()
    seen_singles: set[str] = set()
    seen_playlists: set[str] = set()

    def key_for(node: dict) -> str:
        raw = node.get("@id")
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
        raw = node.get("name")
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
        return str(id(node))

    def walk(value: object) -> None:
        if isinstance(value, dict):
            types = _node_types(value)
            if "MusicAlbum" in types:
                key = key_for(value)
                if key not in seen_albums:
                    seen_albums.add(key)
                    albums.append(value)
                return
            if "MusicPlaylist" in types:
                key = key_for(value)
                if key not in seen_playlists:
                    seen_playlists.add(key)
                    playlists.append(value)
                return
            if "MusicRecording" in types:
                key = key_for(value)
                if key not in seen_singles:
                    seen_singles.add(key)
                    singles.append(value)
                return
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    for raw in LD_JSON_RE.findall(html):
        try:
            walk(json.loads(raw.strip()))
        except Exception:  # noqa: BLE001
            continue
    return albums, singles, playlists


def _artist_entries(node: dict) -> list[dict]:
    raw = node.get("byArtist")
    raw = raw if isinstance(raw, list) else ([raw] if raw else [])
    entries: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        match = ARTIST_SLUG_RE.search(str(item.get("url") or ""))
        slug = match.group(1) if match else None
        key = ("slug", slug) if slug else ("name", name)
        if key in seen:
            continue
        seen.add(key)
        identifier = stable_id("art_", slug) if slug else stable_id("art_", f"name:{name}")
        entries.append({"id": identifier, "name": name, "slug": slug})
    return entries


def artists_of(node: dict, fallback: list[dict] | None = None) -> list[dict]:
    """Resolve artists of a node.

    Prefer artists with a /artist/<slug>/ URL. If none are present, use the
    fallback (the parent album's artists) before deriving an id from the name.
    """
    entries = _artist_entries(node)
    with_slug = [entry for entry in entries if entry["slug"]]
    if with_slug:
        return with_slug
    if fallback:
        return list(fallback)
    return entries


def image_url(node: dict) -> str | None:
    cover = node.get("image")
    if isinstance(cover, list):
        cover = next(
            (
                item
                for item in cover
                if isinstance(item, str) or (isinstance(item, dict) and item.get("url"))
            ),
            None,
        )
    if isinstance(cover, dict):
        cover = cover.get("url")
    if isinstance(cover, str) and cover.strip().startswith("https://"):
        return cover.strip()
    return None


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _shift_iso(value: str | None, seconds: int) -> str | None:
    parsed = _parse_datetime(value)
    if parsed is None:
        return value
    shifted = parsed + timedelta(seconds=seconds)
    return shifted.isoformat().replace("+00:00", "Z")


def _release_year(value: str | None) -> int | None:
    parsed = _parse_datetime(value)
    if parsed is None:
        return None
    year = parsed.year
    if 1900 <= year <= 2100:
        return year
    return None


def _sources_of(node: dict) -> list[dict]:
    sources: list[dict] = []
    seen_urls: set[str] = set()
    for audio in audio_objects(node):
        if not isinstance(audio, dict):
            continue
        url = str(audio.get("contentUrl") or "").strip()
        if not url.startswith("https://") or url in seen_urls:
            continue
        seen_urls.add(url)
        sources.append(
            {
                "source_id": SOURCE_ID,
                "url": url,
                "availability": "unknown",
                "quality": quality_label(audio.get("name"), url),
            }
        )
    sources.sort(
        key=lambda source: int(source["quality"][:-4]) if source["quality"] else -1,
        reverse=True,
    )
    return sources


def _album_items(node: dict) -> list:
    raw = node.get("track")
    if isinstance(raw, dict):
        if isinstance(raw.get("itemListElement"), list):
            return raw["itemListElement"]
        if "audio" in raw:
            return [raw]
        return []
    if isinstance(raw, list):
        return raw
    return []


def parse_track(
    node: dict,
    slug: str,
    genres: list[dict],
    lyrics: str | None = None,
) -> tuple[dict | None, list[dict]]:
    title = str(node.get("name") or "").strip()
    artists = artists_of(node)
    if not title or not artists:
        return None, []
    sources = _sources_of(node)
    if not sources:
        return None, []
    cover = image_url(node)
    published = str(node.get("datePublished") or "").strip() or None
    track = {
        "track_id": stable_id("trk_", slug),
        "title": title,
        "artist_ids": [artist["id"] for artist in artists],
        "genre_ids": [genre["id"] for genre in genres],
        "language": "fa",
        "duration_seconds": duration_seconds(node),
        "cover": {"url": cover} if cover else {},
        "sources": sources,
        "created_at": published,
        "updated_at": published,
    }
    if lyrics:
        track["lyrics"] = lyrics
    return track, artists


def parse_album(
    node: dict, slug: str, genres: list[dict]
) -> tuple[dict | None, list[dict], list[dict]]:
    title = str(node.get("name") or "").strip()
    artists = artists_of(node)
    if not title or not artists:
        return None, [], []

    items = _album_items(node)
    if not items:
        return None, [], []

    published = str(node.get("datePublished") or "").strip() or None
    cover = image_url(node)
    album_id = stable_id("alb_", slug)
    year = _release_year(published)
    album = {
        "album_id": album_id,
        "title": title,
        "artist_ids": [artist["id"] for artist in artists],
        "genre_ids": [genre["id"] for genre in genres],
        "cover": {"url": cover} if cover else {},
        "created_at": published,
        "updated_at": published,
    }
    if year is not None:
        album["release_year"] = year

    page_artists: dict[str, dict] = {artist["id"]: artist for artist in artists}
    tracks: list[dict] = []
    seen_positions: set[int] = set()
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict) or "MusicRecording" not in _node_types(item):
            continue
        track_title = str(item.get("name") or "").strip()
        if not track_title:
            continue
        raw_position = item.get("position")
        position = (
            raw_position
            if isinstance(raw_position, int) and raw_position > 0 and raw_position not in seen_positions
            else index
        )
        while position in seen_positions:
            position += 1
        seen_positions.add(position)

        item_artists = artists_of(item, fallback=artists)
        sources = _sources_of(item)
        if not sources:
            continue
        track_cover = image_url(item) or cover
        # Album pages publish only a date, while the app orders album tracks by
        # created_at. Offsetting by position preserves the album's track order.
        created_at = _shift_iso(published, position - 1)
        track = {
            "track_id": stable_id("trk_", f"{slug}#{position}"),
            "title": track_title,
            "artist_ids": [artist["id"] for artist in item_artists],
            "album_id": album_id,
            "genre_ids": [genre["id"] for genre in genres],
            "language": "fa",
            "duration_seconds": duration_seconds(item),
            "cover": {"url": track_cover} if track_cover else {},
            "sources": sources,
            "created_at": created_at,
            "updated_at": published,
        }
        tracks.append(track)
        for artist in item_artists:
            page_artists.setdefault(artist["id"], artist)

    if not tracks:
        return None, [], []
    return album, tracks, list(page_artists.values())


def parse_page(
    html: str, slug: str, genres: list[dict]
) -> tuple[list[dict], list[dict], list[dict], int]:
    """Parse one post page into (tracks, artists, albums, skipped_playlists)."""
    album_nodes, single_nodes, playlist_nodes = music_documents(html)
    tracks: list[dict] = []
    albums: list[dict] = []
    artists: dict[str, dict] = {}
    seen_tracks: set[str] = set()
    seen_albums: set[str] = set()

    for node in album_nodes:
        album, album_tracks, album_artists = parse_album(node, slug, genres)
        if album is None or not album_tracks:
            continue
        if album["album_id"] in seen_albums:
            continue
        seen_albums.add(album["album_id"])
        albums.append(album)
        for track in album_tracks:
            if track["track_id"] in seen_tracks:
                continue
            seen_tracks.add(track["track_id"])
            tracks.append(track)
        for artist in album_artists:
            artists.setdefault(artist["id"], artist)

    page_lyrics = lyrics_from_html(html)
    for node in single_nodes:
        track, track_artists = parse_track(
            node, slug, genres, lyrics=page_lyrics
        )
        if track is None or track["track_id"] in seen_tracks:
            continue
        seen_tracks.add(track["track_id"])
        tracks.append(track)
        for artist in track_artists:
            artists.setdefault(artist["id"], artist)

    return tracks, list(artists.values()), albums, len(playlist_nodes)


def genres_for_post(post: dict) -> list[dict]:
    genres: list[dict] = []
    seen: set[str] = set()
    for group in ((post.get("_embedded") or {}).get("wp:term") or []):
        for term in group:
            if not isinstance(term, dict) or term.get("taxonomy") != "genre":
                continue
            slug = str(term.get("slug") or "").strip()
            name = str(term.get("name") or "").strip()
            if not slug or not name or slug in seen:
                continue
            seen.add(slug)
            genres.append({"id": stable_id("gen_", slug), "slug": slug, "name": name})
    return genres


def list_posts(
    parser: robotparser.RobotFileParser | None, max_pages: int
) -> list[dict]:
    posts: list[dict] = []
    for page in range(1, min(max_pages, MAX_LIST_PAGES) + 1):
        url = f"{API_POSTS}?per_page=100&page={page}&orderby=date&order=desc&_embed=wp:term"
        if not robots_allows(parser, url):
            log(f"robots.txt disallows listing page {page}; stopping listing")
            break
        try:
            data = json.loads(fetch(url).decode("utf-8"))
        except (RuntimeError, ValueError) as error:
            log(f"listing page {page} failed: {error}; using what we have")
            break
        if not isinstance(data, list) or not data:
            break
        posts.extend(item for item in data if isinstance(item, dict))
        if len(data) < 100:
            break
        time.sleep(REQUEST_DELAY)
    return posts


def load_state() -> dict:
    if STATE_PATH.exists():
        try:
            state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            if (
                isinstance(state, dict)
                and state.get("version") == STATE_VERSION
                and isinstance(state.get("processed"), dict)
            ):
                return state
        except Exception:  # noqa: BLE001
            pass
    # A state version bump reprocesses stored posts once so new metadata
    # (for example lyrics) is backfilled into existing tracks.
    return {"version": STATE_VERSION, "processed": {}}


def save_state(state: dict) -> None:
    STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, sort_keys=True, indent=2),
        encoding="utf-8",
    )


def _existing_catalog_paths() -> list[Path]:
    index_path = OUT / "index.json"
    if index_path.exists():
        try:
            index = json.loads(index_path.read_text(encoding="utf-8"))
        except Exception as error:  # noqa: BLE001
            sys.exit(f"existing index.json is not valid JSON ({error}); fix or delete it")
        paths: list[Path] = []
        for entry in index.get("catalogs") or []:
            if not isinstance(entry, str):
                continue
            name = entry.rstrip("/").rsplit("/", 1)[-1]
            if re.fullmatch(r"catalog(?:-\d+)?\.json", name):
                path = OUT / name
                if path not in paths:
                    paths.append(path)
        if paths:
            return paths
    if (OUT / "catalog.json").exists():
        return [OUT / "catalog.json"]
    return []


def load_existing() -> dict:
    data = {"artists": {}, "albums": {}, "genres": {}, "tracks": {}}
    for path in _existing_catalog_paths():
        if not path.exists():
            sys.exit(f"existing catalog document is missing: {path.name}")
        try:
            catalog = json.loads(path.read_text(encoding="utf-8"))
        except Exception as error:  # noqa: BLE001
            sys.exit(f"existing {path.name} is not valid JSON ({error}); fix or delete it")
        for key in ("artists", "albums", "genres", "tracks"):
            for item in catalog.get(key) or []:
                identifier = item.get(f"{key[:-1]}_id")
                if isinstance(identifier, str):
                    data[key][identifier] = item
    return data


def merge(
    catalog: dict,
    tracks: list[dict],
    artists: list[dict],
    genres: list[dict],
    albums: list[dict] | None = None,
) -> None:
    for album in albums or []:
        album_id = album["album_id"]
        catalog["albums"][album_id] = album
        keep = {track["track_id"] for track in tracks if track.get("album_id") == album_id}
        for track_id in [
            track_id
            for track_id, existing in catalog["tracks"].items()
            if existing.get("album_id") == album_id and track_id not in keep
        ]:
            del catalog["tracks"][track_id]
    for track in tracks:
        catalog["tracks"][track["track_id"]] = track
    for artist in artists:
        catalog["artists"].setdefault(
            artist["id"], {"artist_id": artist["id"], "name": artist["name"]}
        )
    for genre in genres:
        catalog["genres"].setdefault(
            genre["id"], {"genre_id": genre["id"], "name": genre["name"]}
        )


def _prune_catalog(catalog: dict) -> dict:
    # Bale archive metadata is local-only now; strip the old catalog tag to
    # keep every document smaller.
    tracks = {
        track_id: {
            key: value for key, value in track.items() if key != "archive"
        }
        for track_id, track in catalog["tracks"].items()
    }
    used_album_ids = {
        track.get("album_id")
        for track in tracks.values()
        if isinstance(track.get("album_id"), str) and track.get("album_id")
    }
    albums = {
        album_id: album
        for album_id, album in catalog["albums"].items()
        if album_id in used_album_ids
    }
    used_artist_ids: set[str] = set()
    used_genre_ids: set[str] = set()
    for track in tracks.values():
        used_artist_ids.update(track.get("artist_ids") or [])
        used_genre_ids.update(track.get("genre_ids") or [])
    for album in albums.values():
        used_artist_ids.update(album.get("artist_ids") or [])
        used_genre_ids.update(album.get("genre_ids") or [])
    return {
        "artists": {
            key: value
            for key, value in catalog["artists"].items()
            if key in used_artist_ids
        },
        "albums": albums,
        "genres": {
            key: value
            for key, value in catalog["genres"].items()
            if key in used_genre_ids
        },
        "tracks": tracks,
    }


def _item_json(item: dict) -> str:
    return json.dumps(item, ensure_ascii=False, separators=(",", ":"))


def _line_size(item: dict) -> int:
    return 4 + len(_item_json(item).encode("utf-8"))


def _section_empty_size(name: str) -> int:
    return len(f'  "{name}": []'.encode("utf-8"))


def _section_open_size(name: str) -> int:
    return len(f'  "{name}": [\n'.encode("utf-8"))


def _section_growth(existing_count: int, new_line_sizes: list[int], name: str) -> int:
    if not new_line_sizes:
        return 0
    total = sum(new_line_sizes)
    if existing_count == 0:
        return (
            _section_open_size(name)
            - _section_empty_size(name)
            + total
            + (len(new_line_sizes) - 1) * 2
            + _SECTION_CLOSE_SIZE
        )
    return 2 * len(new_line_sizes) + total


def _empty_doc_state() -> dict:
    size = _DOC_FIXED_SIZE + sum(_section_empty_size(name) for name in _SECTION_NAMES)
    return {
        "artists": {},
        "albums": {},
        "genres": {},
        "tracks": [],
        "size": size,
    }


def _render_section(name: str, items: list[dict]) -> str:
    if not items:
        return f'  "{name}": []'
    lines = ",\n".join("    " + _item_json(item) for item in items)
    return f'  "{name}": [\n{lines}\n  ]'


def _render_document(doc: dict) -> bytes:
    text = (
        "{\n"
        '  "schema_version": 1,\n'
        + _render_section("artists", doc["artists"])
        + ",\n"
        + _render_section("albums", doc["albums"])
        + ",\n"
        + _render_section("genres", doc["genres"])
        + ",\n"
        + _render_section("tracks", doc["tracks"])
        + "\n}\n"
    )
    return text.encode("utf-8")


def _build_units(catalog: dict) -> list[dict]:
    tracks = sorted(
        catalog["tracks"].values(),
        key=lambda track: (str(track.get("updated_at") or ""), track["track_id"]),
        reverse=True,
    )
    albums = catalog["albums"]
    by_album: dict[str, list[dict]] = {}
    for track in tracks:
        album_id = track.get("album_id")
        if isinstance(album_id, str) and album_id in albums:
            by_album.setdefault(album_id, []).append(track)

    units: list[dict] = []
    seen_albums: set[str] = set()
    for track in tracks:
        album_id = track.get("album_id")
        if isinstance(album_id, str) and album_id in albums:
            if album_id in seen_albums:
                continue
            seen_albums.add(album_id)
            group = sorted(
                by_album[album_id],
                key=lambda item: (str(item.get("created_at") or ""), item["track_id"]),
            )
            units.append({"album": albums[album_id], "tracks": group})
        else:
            units.append({"album": None, "tracks": [track]})
    return units


def _measure_unit(cur: dict, unit: dict, objects: dict) -> tuple[int, dict]:
    artist_ids: set[str] = set()
    genre_ids: set[str] = set()
    album_ids: set[str] = set()
    for track in unit["tracks"]:
        artist_ids.update(track.get("artist_ids") or [])
        genre_ids.update(track.get("genre_ids") or [])
        album_id = track.get("album_id")
        if isinstance(album_id, str) and album_id in objects["albums"]:
            album_ids.add(album_id)
    album = unit["album"]
    if album is not None:
        album_ids.add(album["album_id"])
        artist_ids.update(album.get("artist_ids") or [])
        genre_ids.update(album.get("genre_ids") or [])

    new_artist_ids = sorted(i for i in artist_ids if i not in cur["artists"])
    new_album_ids = sorted(i for i in album_ids if i not in cur["albums"])
    new_genre_ids = sorted(i for i in genre_ids if i not in cur["genres"])

    for identifier in new_artist_ids:
        if identifier not in objects["artists"]:
            sys.exit(f"catalog references missing artist {identifier}")
    for identifier in new_album_ids:
        if identifier not in objects["albums"]:
            sys.exit(f"catalog references missing album {identifier}")
    for identifier in new_genre_ids:
        if identifier not in objects["genres"]:
            sys.exit(f"catalog references missing genre {identifier}")

    growth = 0
    growth += _section_growth(
        len(cur["artists"]),
        [_line_size(objects["artists"][i]) for i in new_artist_ids],
        "artists",
    )
    growth += _section_growth(
        len(cur["albums"]),
        [_line_size(objects["albums"][i]) for i in new_album_ids],
        "albums",
    )
    growth += _section_growth(
        len(cur["genres"]),
        [_line_size(objects["genres"][i]) for i in new_genre_ids],
        "genres",
    )
    growth += _section_growth(
        len(cur["tracks"]),
        [_line_size(track) for track in unit["tracks"]],
        "tracks",
    )
    return growth, {
        "artists": new_artist_ids,
        "albums": new_album_ids,
        "genres": new_genre_ids,
    }


def _finalize_doc_state(state: dict) -> dict:
    return {
        "artists": [state["artists"][key] for key in sorted(state["artists"])],
        "albums": [state["albums"][key] for key in sorted(state["albums"])],
        "genres": [state["genres"][key] for key in sorted(state["genres"])],
        "tracks": list(state["tracks"]),
    }


def _pack_documents(units: list[dict], objects: dict) -> list[dict]:
    pending = deque(units)
    docs: list[dict] = []
    cur = _empty_doc_state()
    while pending:
        unit = pending.popleft()
        growth, additions = _measure_unit(cur, unit, objects)
        if cur["tracks"] and cur["size"] + growth > MAX_CATALOG_BYTES:
            docs.append(cur)
            cur = _empty_doc_state()
            growth, additions = _measure_unit(cur, unit, objects)
        if not cur["tracks"] and cur["size"] + growth > MAX_CATALOG_BYTES:
            if unit["album"] is not None and len(unit["tracks"]) > 1:
                for track in reversed(unit["tracks"]):
                    pending.appendleft({"album": unit["album"], "tracks": [track]})
                continue
            track_id = unit["tracks"][0]["track_id"] if unit["tracks"] else "?"
            sys.exit(
                f"track {track_id} alone exceeds the {MAX_CATALOG_BYTES}-byte document limit"
            )
        for identifier in additions["artists"]:
            cur["artists"][identifier] = objects["artists"][identifier]
        for identifier in additions["albums"]:
            cur["albums"][identifier] = objects["albums"][identifier]
        for identifier in additions["genres"]:
            cur["genres"][identifier] = objects["genres"][identifier]
        cur["tracks"].extend(unit["tracks"])
        cur["size"] += growth
    if cur["tracks"]:
        docs.append(cur)
    return docs


def save_catalog(catalog: dict, base_url: str) -> None:
    total = len(catalog["tracks"])
    if total == 0:
        sys.exit("no tracks collected; refusing to write an empty catalog")
    if total > MAX_TRACKS:
        sys.exit(f"{total} tracks exceeds the app limit of {MAX_TRACKS}")

    catalog = _prune_catalog(catalog)
    artists = sorted(catalog["artists"].values(), key=lambda artist: artist["artist_id"])
    genres = sorted(catalog["genres"].values(), key=lambda genre: genre["genre_id"])
    albums = sorted(catalog["albums"].values(), key=lambda album: album["album_id"])
    objects = {
        "artists": {item["artist_id"]: item for item in artists},
        "genres": {item["genre_id"]: item for item in genres},
        "albums": {item["album_id"]: item for item in albums},
    }

    units = _build_units(catalog)
    states = _pack_documents(units, objects)
    if len(states) > MAX_CATALOG_DOCUMENTS:
        sys.exit(
            f"catalog needs {len(states)} documents; app limit is "
            f"{MAX_CATALOG_DOCUMENTS}"
        )

    base = base_url.rstrip("/")
    names: list[str] = []
    urls: list[str] = []
    written: list[tuple[str, int, int]] = []
    digest = hashlib.sha256()
    for index, state in enumerate(states, start=1):
        doc = _finalize_doc_state(state)
        data = _render_document(doc)
        digest.update(data)
        if len(data) > MAX_CATALOG_BYTES:
            sys.exit(
                f"catalog document {index} is {len(data)} bytes; over the "
                f"{MAX_CATALOG_BYTES}-byte app limit"
            )
        name = "catalog.json" if index == 1 else f"catalog-{index}.json"
        (OUT / name).write_bytes(data)
        names.append(name)
        urls.append(f"{base}/{name}")
        written.append((name, len(data), len(doc["tracks"])))

    keep = set(names)
    for old in OUT.glob("catalog-*.json"):
        if old.name not in keep:
            old.unlink()

    # A content revision lets the app detect real catalog changes even though
    # document URLs stay the same; updated_at is preserved while unchanged.
    revision = digest.hexdigest()
    updated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    try:
        previous = json.loads((OUT / "index.json").read_text(encoding="utf-8"))
        if isinstance(previous, dict) and previous.get("revision") == revision:
            if isinstance(previous.get("updated_at"), str):
                updated_at = previous["updated_at"]
    except Exception:  # noqa: BLE001
        pass
    index = {
        "version": 1,
        "revision": revision,
        "updated_at": updated_at,
        "catalogs": urls,
    }
    (OUT / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    log(
        f"wrote {total} tracks, {len(albums)} albums, {len(artists)} artists, "
        f"{len(genres)} genres in {len(states)} document(s)"
    )
    for name, size, track_count in written:
        log(f"  {name}: {track_count} tracks, {size} bytes")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--max-posts",
        type=int,
        default=int(os.environ.get("MAX_POSTS", "2000")),
        help="maximum new post pages to fetch this run (default 2000)",
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("CATALOG_BASE_URL", "https://example.invalid/catalog"),
        help="public base URL of the catalog folder, used inside index.json",
    )
    parser.add_argument(
        "--max-list-pages",
        type=int,
        default=MAX_LIST_PAGES,
        help="maximum REST listing pages (100 posts each) to enumerate",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    check_permission()
    robots = load_robots()
    OUT.mkdir(exist_ok=True)

    state = load_state()
    catalog = load_existing()
    log(
        f"existing catalog: {len(catalog['tracks'])} tracks, "
        f"{len(catalog['albums'])} albums, {len(state['processed'])} posts processed"
    )

    log("listing posts via WordPress REST API ...")
    posts = list_posts(robots, args.max_list_pages)
    log(f"listed {len(posts)} posts")

    fresh = [post for post in posts if post.get("slug") and post["slug"] not in state["processed"]]
    log(f"{len(fresh)} new posts; fetching up to {args.max_posts}")

    added = 0
    for post in fresh[: max(0, args.max_posts)]:
        slug = str(post["slug"])
        link = str(post.get("link") or f"{SITE}/?p={post.get('id')}")
        if not robots_allows(robots, link):
            log(f"  robots disallows {slug}; marking processed")
            state["processed"][slug] = "robots-disallowed"
            continue
        try:
            html = fetch(link, accept="text/html").decode("utf-8", "replace")
            genres = genres_for_post(post)
            page_tracks, page_artists, page_albums, playlist_count = parse_page(
                html, slug, genres
            )
            if page_tracks:
                merge(catalog, page_tracks, page_artists, genres, page_albums)
                added += len(page_tracks)
                if page_albums:
                    for album in page_albums:
                        count = sum(
                            1
                            for track in page_tracks
                            if track.get("album_id") == album["album_id"]
                        )
                        log(f"  + {slug}: album «{album['title']}» ({count} track(s))")
                else:
                    log(f"  + {slug}: {len(page_tracks)} track(s)")
            elif playlist_count:
                log(f"  - {slug}: playlist (skipped)")
            else:
                log(f"  - {slug}: no audio (skipped)")
            state["processed"][slug] = datetime.now(timezone.utc).isoformat()
        except RuntimeError as error:
            log(f"  ! {slug}: {error} (will retry next run)")
        if len(state["processed"]) % 25 == 0:
            save_state(state)
        time.sleep(REQUEST_DELAY)

    save_catalog(catalog, args.base_url)
    save_state(state)
    log(f"done: +{added} tracks this run")


if __name__ == "__main__":
    main()
