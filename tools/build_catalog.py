#!/usr/bin/env python3
"""Build the Persian Music Cloud catalog from biamusic.ir.

Safety rails:
- PERMISSION.md must record a real permission grant or the script exits.
- robots.txt is fetched and respected for every URL.
- Sequential requests only, with a configurable delay and a custom User-Agent.
- Incremental: catalog/state.json remembers processed post slugs, so runs only
  fetch pages that are new or previously failed.
- Only public HTTPS JSON-LD data and public audio URLs are collected.

Output: catalog/catalog.json, catalog/index.json, catalog/state.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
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
MAX_TRACKS = 20000
KNOWN_KBPS = {64, 96, 112, 128, 192, 256, 320}
SOURCE_ID = "biamusic"

LD_JSON_RE = re.compile(
    r"<script[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
    re.DOTALL | re.IGNORECASE,
)
ARTIST_SLUG_RE = re.compile(r"/artist/([^/]+)/?")
DURATION_RE = re.compile(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$")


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


def music_recordings(html: str) -> list[dict]:
    nodes: list[dict] = []

    def walk(value: object) -> None:
        if isinstance(value, dict):
            types = value.get("@type")
            types = types if isinstance(types, list) else [types]
            if any(t == "MusicRecording" for t in types):
                nodes.append(value)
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
    return nodes


def artists_of(node: dict) -> list[dict]:
    raw = node.get("byArtist")
    raw = raw if isinstance(raw, list) else ([raw] if raw else [])
    artists: list[dict] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        match = ARTIST_SLUG_RE.search(str(item.get("url") or ""))
        if not name or not match or match.group(1) in seen:
            continue
        slug = match.group(1)
        seen.add(slug)
        artists.append({"id": stable_id("art_", slug), "name": name, "slug": slug})
    return artists


def parse_track(node: dict, slug: str, genres: list[dict]) -> tuple[dict | None, list[dict]]:
    title = str(node.get("name") or "").strip()
    artists = artists_of(node)
    if not title or not artists:
        return None, []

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
    if not sources:
        return None, []

    sources.sort(
        key=lambda source: int(source["quality"][:-4]) if source["quality"] else -1,
        reverse=True,
    )

    cover = node.get("image")
    if isinstance(cover, list):
        cover = next((item for item in cover if isinstance(item, str)), None)
    published = str(node.get("datePublished") or "").strip() or None

    track = {
        "track_id": stable_id("trk_", slug),
        "title": title,
        "artist_ids": [artist["id"] for artist in artists],
        "genre_ids": [genre["id"] for genre in genres],
        "language": "fa",
        "duration_seconds": duration_seconds(node),
        "cover": {"url": cover} if isinstance(cover, str) and cover.startswith("https://") else {},
        "sources": sources,
        "archive": {
            "metadata_registered": True,
            "audio_archive_status": "external",
            "bale": {"channel_id": None, "message_id": None, "file_id": None, "quality": None},
        },
        "created_at": published,
        "updated_at": published,
    }
    return track, artists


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
            if isinstance(state, dict) and isinstance(state.get("processed"), dict):
                return state
        except Exception:  # noqa: BLE001
            pass
    return {"version": 1, "processed": {}}


def save_state(state: dict) -> None:
    STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, sort_keys=True, indent=2),
        encoding="utf-8",
    )


def load_existing() -> dict:
    data = {"artists": {}, "albums": {}, "genres": {}, "tracks": {}}
    path = OUT / "catalog.json"
    if not path.exists():
        return data
    try:
        catalog = json.loads(path.read_text(encoding="utf-8"))
    except Exception as error:  # noqa: BLE001
        sys.exit(f"existing catalog.json is not valid JSON ({error}); fix or delete it")
    for key in ("artists", "albums", "genres", "tracks"):
        for item in catalog.get(key) or []:
            identifier = item.get(f"{key[:-1]}_id")
            if isinstance(identifier, str):
                data[key][identifier] = item
    return data


def merge(catalog: dict, tracks: list[dict], artists: list[dict], genres: list[dict]) -> None:
    for track in tracks:
        catalog["tracks"][track["track_id"]] = track
    for artist in artists:
        catalog["artists"].setdefault(artist["id"], {"artist_id": artist["id"], "name": artist["name"]})
    for genre in genres:
        catalog["genres"].setdefault(genre["id"], {"genre_id": genre["id"], "name": genre["name"]})


def save_catalog(catalog: dict, base_url: str) -> None:
    total = len(catalog["tracks"])
    if total == 0:
        sys.exit("no tracks collected; refusing to write an empty catalog")
    if total > MAX_TRACKS:
        sys.exit(f"{total} tracks exceeds the app limit of {MAX_TRACKS}")

    tracks = sorted(
        catalog["tracks"].values(),
        key=lambda track: (str(track.get("updated_at") or ""), track["track_id"]),
        reverse=True,
    )
    artists = sorted(catalog["artists"].values(), key=lambda artist: artist["artist_id"])
    genres = sorted(catalog["genres"].values(), key=lambda genre: genre["genre_id"])
    albums = sorted(catalog["albums"].values(), key=lambda album: album["album_id"])
    document = {
        "schema_version": 1,
        "artists": artists,
        "albums": albums,
        "genres": genres,
        "tracks": tracks,
    }
    catalog_path = OUT / "catalog.json"
    catalog_path.write_text(
        json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    size = catalog_path.stat().st_size
    if size > 8 * 1024 * 1024:
        sys.exit(f"catalog.json is {size} bytes; over the 8 MiB app limit; split it")

    index = {"version": 1, "catalogs": [f"{base_url.rstrip('/')}/catalog.json"]}
    (OUT / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    log(f"wrote {total} tracks, {len(artists)} artists, {len(genres)} genres ({size} bytes)")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--max-posts",
        type=int,
        default=int(os.environ.get("MAX_POSTS", "500")),
        help="maximum new post pages to fetch this run (default 500)",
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
    log(f"existing catalog: {len(catalog['tracks'])} tracks, {len(state['processed'])} posts processed")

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
            page_tracks: list[dict] = []
            page_artists: list[dict] = []
            seen_ids: set[str] = set()
            for node in music_recordings(html):
                track, artists = parse_track(node, slug, genres)
                if track and track["track_id"] not in seen_ids:
                    seen_ids.add(track["track_id"])
                    page_tracks.append(track)
                    page_artists.extend(artists)
            if page_tracks:
                merge(catalog, page_tracks, page_artists, genres)
                added += len(page_tracks)
                log(f"  + {slug}: {len(page_tracks)} track(s)")
            else:
                log(f"  - {slug}: no audio (skipped)")
            state["processed"][slug] = datetime.now(timezone.utc).isoformat()
        except RuntimeError as error:
            log(f"  ! {slug}: {error} (will retry next run)")
        if len(state["processed"]) % 25 == 0:
            save_state(state)
        time.sleep(REQUEST_DELAY)

    save_state(state)
    save_catalog(catalog, args.base_url)
    log(f"done: +{added} tracks this run")


if __name__ == "__main__":
    main()
