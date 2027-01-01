#!/usr/bin/env python3
"""Adapter for musicbaran1.ir (WordPress site with a custom music post type).

The site does not expose its ``music`` post type through the WordPress REST
API, so this adapter discovers pages from the public sitemaps and parses the
public HTML of each page:

* ``/music/<slug>/`` single pages: player/download links, cover, dates, lyrics
  block (``div.text_music .txt``) and Persian title/artist when published in
  the current layout.
* ``/music/<slug>/`` album pages: the track table (``tr[data-count]`` rows)
  or, for legacy albums, the direct MP3 links in the details block.

This module only parses and discovers. Catalog merging, cross-source
deduplication and ID resolution live in ``build_catalog.py``.
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

SITE = "https://musicbaran1.ir"
SOURCE_ID = "musicbaran"
ID_PREFIX = "mbr"
SITEMAP_INDEX = SITE + "/sitemap.xml"
SLUG_CACHE_NAME = "musicbaran-slugs.json"
STATE_FILE_NAME = "state-musicbaran.json"
STATE_VERSION = 1
SLUG_CACHE_VERSION = 1
KNOWN_KBPS = {64, 96, 112, 128, 192, 256, 320}

_DIACRITICS_RE = re.compile("[\u064b-\u065f\u0670\u0640]")
_ZERO_WIDTH_RE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
_NON_WORD_RE = re.compile(r"[^\w\u0600-\u06ff]+", re.UNICODE)
_TRANSLATION = str.maketrans(
    {
        "ي": "ی",
        "ى": "ی",
        "ك": "ک",
        "ة": "ه",
        "ۀ": "ه",
        "ہ": "ه",
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ٱ": "ا",
        "ؤ": "و",
        "ئ": "ی",
        "٠": "0",
        "١": "1",
        "٢": "2",
        "٣": "3",
        "٤": "4",
        "٥": "5",
        "٦": "6",
        "٧": "7",
        "٨": "8",
        "٩": "9",
        "۰": "0",
        "۱": "1",
        "۲": "2",
        "۳": "3",
        "۴": "4",
        "۵": "5",
        "۶": "6",
        "۷": "7",
        "۸": "8",
        "۹": "9",
    }
)

_TITLE_PREFIXES = (
    "دانلود آهنگ جدید",
    "دانلود آهنگ",
    "دانلود آلبوم",
    "دانلود موزیک ویدیو",
    "دانلود موزیک",
    "دانلود ترانه",
    "آهنگ جدید",
    "موزیک جدید",
    "ترانه جدید",
    "آهنگ",
    "موزیک",
    "ترانه",
    "آلبوم",
)

_HEADER_RE = re.compile(
    r'<header[^>]*class="[^"]*\btitle\b[^"]*"[^>]*>(.*?)</header>',
    re.DOTALL | re.IGNORECASE,
)
_ARTIST_LINK_RE = re.compile(
    r'<a\b[^>]*href=["\'][^"\']*/artists/([^"\'/?#]+)/?[^"\']*["\'][^>]*>(.*?)</a>',
    re.DOTALL | re.IGNORECASE,
)
_TAG_LINK_RE = re.compile(
    r'<a\b[^>]*href=["\'][^"\']*/tag/[^"\']*["\'][^>]*>(.*?)</a>',
    re.DOTALL | re.IGNORECASE,
)
_HREF_RE = re.compile(r'href=["\']([^"\']+)["\']', re.IGNORECASE)
_ATTR_TITLE_RE = re.compile(r'title=["\']([^"\']*)["\']', re.IGNORECASE)
_MP3_URL_RE = re.compile(r'https?://[^"\'\s<>]+\.mp3(?:\?[^"\'\s<>]*)?', re.IGNORECASE)
_QUALITY_RE = re.compile(r"(?<!\d)(64|96|112|128|192|256|320)(?!\d)")
_YEAR_RE = re.compile(r"Year\s+of\s+Release\s*:\s*(\d{4})", re.IGNORECASE)
_ROWS_RE = re.compile(
    r'<tr[^>]*(?:data-count=["\']?(\d+)["\']?|id=["\']track_(\d+)["\'])[^>]*>(.*?)</tr>',
    re.DOTALL | re.IGNORECASE,
)
_TD_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.DOTALL | re.IGNORECASE)


def clean_text(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = _ZERO_WIDTH_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def normalize_text(value: object) -> str:
    """Normalize Persian/Arabic text for matching titles, artists and albums."""
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = text.translate(_TRANSLATION)
    text = _DIACRITICS_RE.sub("", text)
    text = _ZERO_WIDTH_RE.sub(" ", text)
    text = text.lower()
    text = _NON_WORD_RE.sub(" ", text)
    return " ".join(text.split())


def strip_title_prefixes(value: object) -> str:
    text = clean_text(value)
    changed = True
    while changed:
        changed = False
        for prefix in _TITLE_PREFIXES:
            if text == prefix:
                text = ""
                changed = True
                break
            if text.startswith(prefix + " "):
                text = text[len(prefix):].strip(" -–—:،,|")
                changed = True
                break
    return text


def clean_title(value: object) -> str:
    text = strip_title_prefixes(value)
    text = text.strip(" .…|-–—")
    text = re.sub(r"\s*[\-–—]\s*(?:HD|HQ|Official(?:\s+Video)?)\s*$", "", text, flags=re.IGNORECASE)
    return clean_text(text)


def match_title_key(value: object) -> str:
    return normalize_text(strip_title_prefixes(value))


def match_album_title_key(value: object) -> str:
    text = strip_title_prefixes(value)
    return normalize_text(text)


def album_title_keys(value: object) -> list[str]:
    """Return matching keys for an album title, including an edition-less one."""
    base = strip_title_prefixes(value)
    keys: list[str] = []

    def add(raw: str) -> None:
        key = normalize_text(raw)
        if key and key not in keys:
            keys.append(key)

    add(base)
    # Drop common edition suffixes so "پریچه (Digital)" matches "پریچه".
    no_paren = re.sub(r"\s*[\(\[（][^()\[\]（）]*[\)\]）]\s*", " ", base)
    add(no_paren)
    no_edition = re.sub(
        r"\s*(?:نسخه\s+(?:ریمستر(?:\s+شده)?|اصلی|دیجیتال|کامل|ویژه)|"
        r"remaster(?:ed)?(?:\s+version)?|digital(?:\s+version)?|deluxe(?:\s+edition)?|"
        r"original(?:\s+version)?)\s*$",
        "",
        no_paren,
        flags=re.IGNORECASE,
    )
    add(no_edition)
    return keys


def _strip_scripts(value: str) -> str:
    value = re.sub(r"<script\b.*?</script>", " ", value or "", flags=re.DOTALL | re.IGNORECASE)
    return re.sub(r"<style\b.*?</style>", " ", value, flags=re.DOTALL | re.IGNORECASE)


def plain_text(fragment: object) -> str:
    text = _strip_scripts(str(fragment or ""))
    text = re.sub(r"<br\s*/?>|</p\s*>|</div\s*>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    return clean_text(_unescape(text))


def text_lines(fragment: object) -> list[str]:
    text = _strip_scripts(str(fragment or ""))
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</(?:p|div|li)\s*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = _unescape(text)
    lines: list[str] = []
    for line in text.splitlines():
        line = clean_text(line)
        if line:
            lines.append(line)
    return lines


def _unescape(value: str) -> str:
    import html as _html

    return _html.unescape(value)


def quality_label(text: object) -> str | None:
    match = _QUALITY_RE.search(str(text or ""))
    if not match:
        return None
    value = int(match.group(1))
    if value not in KNOWN_KBPS:
        return None
    return f"{value}kbps"


def _normalize_url_key(url: str) -> str:
    return unquote(url).strip().lower()


def _add_source(
    found: dict[str, dict],
    raw_url: str,
    base_url: str,
    label: str = "",
) -> None:
    import html as _html

    raw_url = _html.unescape(str(raw_url or "")).strip()
    if not raw_url:
        return
    absolute = urljoin(base_url, raw_url)
    parsed = urlparse(absolute)
    if parsed.scheme not in ("http", "https"):
        return
    if not parsed.path.lower().endswith(".mp3"):
        return
    key = _normalize_url_key(absolute)
    quality = quality_label(label) or quality_label(unquote(parsed.path.rsplit("/", 1)[-1]))
    existing = found.get(key)
    if existing is None:
        source = {
            "source_id": SOURCE_ID,
            "url": absolute,
            "availability": "unknown",
        }
        if quality:
            source["quality"] = quality
        found[key] = source
    elif quality and not existing.get("quality"):
        existing["quality"] = quality


def extract_sources(fragment: str, base_url: str, default_quality: str | None = None) -> list[dict]:
    found: dict[str, dict] = {}
    for match in re.finditer(r"<a\b([^>]*)>(.*?)</a>", fragment or "", re.DOTALL | re.IGNORECASE):
        attrs, inner = match.group(1), match.group(2)
        href_match = _HREF_RE.search(attrs)
        if not href_match:
            continue
        raw_url = href_match.group(1)
        if ".mp3" not in raw_url.lower():
            continue
        title_match = _ATTR_TITLE_RE.search(attrs)
        label = " ".join(
            filter(None, [title_match.group(1) if title_match else "", plain_text(inner)])
        )
        _add_source(found, raw_url, base_url, label)
    # Inline player configuration (jPlayer setMedia) and any remaining quoted URLs.
    for match in re.finditer(r'["\']([^"\']+\.mp3(?:\?[^"\']*)?)["\']', fragment or "", re.IGNORECASE):
        _add_source(found, match.group(1), base_url, "")
    if not found:
        for match in _MP3_URL_RE.finditer(fragment or ""):
            _add_source(found, match.group(0), base_url, "")
    sources = []
    for source in found.values():
        if default_quality and not source.get("quality"):
            source["quality"] = default_quality
        sources.append(source)
    quality_order = {"64kbps": 64, "96kbps": 96, "112kbps": 112, "128kbps": 128, "192kbps": 192, "256kbps": 256, "320kbps": 320}
    sources.sort(key=lambda item: quality_order.get(str(item.get("quality") or ""), -1), reverse=True)
    return sources


_ANCHOR_RE = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.DOTALL | re.IGNORECASE)
_META_RE = re.compile(r"<meta\b[^>]*>", re.IGNORECASE)
_ATTR_CONTENT_RE = re.compile(r'content=["\']([^"\']*)["\']', re.IGNORECASE)
_ATTR_PROP_RE = re.compile(r'(?:property|name)=["\']([^"\']+)["\']', re.IGNORECASE)


def _unescape(value: str) -> str:
    import html as _html

    return _html.unescape(value)


def _meta_content(html_text: str, key: str) -> str:
    for tag in _META_RE.findall(html_text or ""):
        prop = _ATTR_PROP_RE.search(tag)
        if not prop or prop.group(1).lower() != key.lower():
            continue
        content = _ATTR_CONTENT_RE.search(tag)
        if content:
            return clean_text(_unescape(content.group(1)))
    return ""


def _iso_or_none(value: object) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _extract_header(article: str) -> tuple[str, str, str]:
    match = _HEADER_RE.search(article)
    header = match.group(1) if match else ""
    if not header:
        # Some legacy pages still have h2/h3 but no header wrapper.
        i = article.find("<h2")
        if i >= 0:
            j = article.find("</header>", i)
            header = article[i:j] if j > i else article[i:i + 2000]
    h2_region = ""
    lower = header.lower()
    start = lower.find("<h2")
    if start >= 0:
        rest = header[start:]
        rest_lower = rest.lower()
        ends = [pos for pos in (rest_lower.find("</h2>"), rest_lower.find("<h3"), rest_lower.find("</header")) if pos >= 0]
        end = min(ends) if ends else len(rest)
        h2_region = rest[:end]
    h3_match = re.search(r"<h3[^>]*>(.*?)</h3>", header, re.DOTALL | re.IGNORECASE)
    return header, h2_region, h3_match.group(1) if h3_match else ""


def _anchor_href(attrs: str) -> str:
    match = _HREF_RE.search(attrs or "")
    return _unescape(match.group(1)).strip() if match else ""


def _extract_artists(header: str) -> list[dict]:
    artists: list[dict] = []
    seen: set[str] = set()
    for match in _ANCHOR_RE.finditer(header or ""):
        attrs, inner = match.group(1), match.group(2)
        href = _anchor_href(attrs)
        if "/artists/" not in href:
            continue
        slug = unquote(urlparse(href).path.rstrip("/").rsplit("/", 1)[-1]).strip()
        title_match = _ATTR_TITLE_RE.search(attrs)
        name = clean_text(title_match.group(1)) if title_match else ""
        if not name:
            name = plain_text(inner)
        if not name or name.lower() == "artists":
            continue
        key = normalize_text(name) or slug
        if not key or key in seen:
            continue
        seen.add(key)
        artists.append({"name": name, "slug": slug})
    return artists


def _extract_tag_title(h2_region: str) -> str:
    for match in _ANCHOR_RE.finditer(h2_region or ""):
        attrs, inner = match.group(1), match.group(2)
        href = _anchor_href(attrs)
        if "/tag/" not in href:
            continue
        title_match = _ATTR_TITLE_RE.search(attrs)
        value = plain_text(inner) or (clean_text(title_match.group(1)) if title_match else "")
        value = clean_text(value)
        if value:
            return value
    return ""


def _parse_name_phrase(text: str) -> tuple[str, str]:
    """Parse ``... ARTIST با نام TITLE`` / ``... ARTIST به نام TITLE``."""
    text = clean_text(text)
    match = re.search(r"(?:با|به)\s+نام\s+(.+)$", text)
    if not match:
        return "", ""
    title = clean_title(match.group(1))
    prefix = text[:match.start()].strip(" -–—:،,")
    prefix = re.sub(r"^\s*دانلود\s+", "", prefix)
    markers = list(
        re.finditer(r"(?:زیبای|زیبا|جدید|آهنگ|موزیک|ترانه|آلبوم)\s+", prefix)
    )
    if markers:
        prefix = prefix[markers[-1].end():]
    artist = clean_title(prefix)
    return artist, title


def clean_legacy_album_title(value: object) -> str:
    """Trim quality/download boilerplate that legacy album headlines include."""
    text = clean_title(value)
    text = re.split(
        r"\s+(?:با\s+(?:سه|دو|چند)?\s*کیفیت|با\s+کیفیت|MP3\b|FLAC\b|WAV\b|"
        r"دانلود\b|Rapidshare\b|Directlink\b|لینک\b)",
        text,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    text = re.sub(r"\d{1,2}\s+[A-Za-z].*\.mp3$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\.mp3$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"[\s\-–—|:،,]+$", "", text)
    return clean_text(text)


def _split_h3(text: str) -> tuple[str, str]:
    text = clean_text(text)
    if not text:
        return "", ""
    match = re.search(r"\s+[–—-]\s+", text)
    if not match:
        return "", clean_title(text)
    artist = clean_title(text[:match.start()])
    title = clean_title(text[match.end():])
    return artist, title


def _extract_text_music(article: str) -> tuple[str, str]:
    """Return (title header text, lyrics text) from ``div.text_music``."""
    index = article.find('class="text_music"')
    if index < 0:
        return "", ""
    segment = article[index:index + 20000]
    title_match = re.search(r'<div[^>]*class="[^"]*\btitle\b[^"]*"[^>]*>(.*?)</div>', segment, re.DOTALL | re.IGNORECASE)
    title_text = plain_text(title_match.group(1)) if title_match else ""
    body_match = re.search(r'<div[^>]*class="[^"]*\btxt\b[^"]*"[^>]*>(.*?)</div>', segment, re.DOTALL | re.IGNORECASE)
    if not body_match:
        return title_text, ""
    lines = [line for line in text_lines(body_match.group(1)) if line and line != "&nbsp;"]
    if len(lines) < 2:
        return title_text, ""
    lyrics = "\n".join(lines)
    if len(normalize_text(lyrics)) < 25:
        return title_text, ""
    return title_text, lyrics[:8000]


def _extract_cover(html_text: str, article: str) -> str | None:
    cover = _meta_content(html_text, "og:image")
    if cover:
        return cover
    match = re.search(
        r'<figure[^>]*>.*?<img[^>]+src=["\']([^"\']+)["\']',
        article,
        re.DOTALL | re.IGNORECASE,
    )
    if match:
        return _unescape(match.group(1)).strip()
    return None


def _trim_related(article: str) -> str:
    body = article
    for marker in ('<section class="offer"', 'class="comments"', 'class="more_music_title"'):
        index = body.find(marker)
        if index > 0:
            body = body[:index]
    return body


def _parse_album_rows(article: str, url: str, default_quality: str | None) -> list[dict]:
    tracks: list[dict] = []
    seen_urls: set[str] = set()
    for match in _ROWS_RE.finditer(article):
        position = int(match.group(1) or match.group(2) or 0)
        row = match.group(3) or ""
        cells = _TD_RE.findall(row)
        title = plain_text(cells[2]) if len(cells) > 2 else ""
        sources = extract_sources(row, url, default_quality=default_quality)
        if not sources:
            data_href = re.search(r'data-href=["\']([^"\']+)["\']', row, re.IGNORECASE)
            if data_href:
                sources = extract_sources(f'<a href="{data_href.group(1)}"></a>', url, default_quality=default_quality)
        if not sources:
            continue
        if not title:
            filename = unquote(urlparse(sources[0]["url"]).path.rsplit("/", 1)[-1])
            title = re.sub(r"^\d+\s*[-._]*\s*", "", re.sub(r"\.mp3$", "", filename, flags=re.IGNORECASE)).strip()
        title = clean_text(title)
        if not title:
            continue
        lyrics = ""
        lyrics_match = re.search(r'data-lyrics?=["\']([^"\']+)["\']', row, re.IGNORECASE)
        if lyrics_match:
            lyrics = clean_text(_unescape(lyrics_match.group(1)))
        key_urls = {_normalize_url_key(source["url"]) for source in sources}
        if key_urls and key_urls.issubset(seen_urls):
            continue
        seen_urls.update(key_urls)
        tracks.append(
            {
                "position": position if position > 0 else len(tracks) + 1,
                "title": title,
                "sources": sources,
                "lyrics": lyrics or None,
            }
        )
    tracks.sort(key=lambda item: item["position"])
    return tracks


def _parse_legacy_album_tracks(article: str, url: str) -> list[dict]:
    index = article.find('class="details"')
    region = article[index:] if index >= 0 else article
    region = _trim_related(region)
    grouped: dict[str, dict] = {}
    order: list[str] = []
    for match in _ANCHOR_RE.finditer(region):
        attrs, inner = match.group(1), match.group(2)
        href = _anchor_href(attrs)
        if ".mp3" not in href.lower():
            continue
        sources = extract_sources(match.group(0), url)
        if not sources:
            continue
        url_key = _normalize_url_key(sources[0]["url"])
        filename = unquote(urlparse(sources[0]["url"]).path.rsplit("/", 1)[-1])
        base = re.sub(r"\.mp3$", "", filename, flags=re.IGNORECASE)
        base = re.sub(r"\s*[\(\[]\s*(?:64|96|112|128|192|256|320)\s*(?:kbps|kb)?\s*[\)\]]\s*$", "", base, flags=re.IGNORECASE)
        base_key = normalize_text(base)
        if not base_key:
            base_key = url_key
        label = plain_text(inner)
        label = re.sub(r"\.mp3$", "", label, flags=re.IGNORECASE).strip()
        number_match = re.match(r"^(\d{1,3})\s*[-._)]*\s*(.+)$", label or base)
        position = int(number_match.group(1)) if number_match else 0
        title = number_match.group(2) if number_match else (label or base)
        title = re.sub(r"^\d{1,3}\s*[-._)]*\s*", "", clean_text(title))
        title = re.sub(r"\s*[\(\[]\s*(?:64|96|112|128|192|256|320)\s*(?:kbps|kb)?\s*[\)\]]\s*$", "", title, flags=re.IGNORECASE).strip()
        if base_key not in grouped:
            grouped[base_key] = {
                "position": position if position > 0 else len(grouped) + 1,
                "title": title or base,
                "sources": [],
                "lyrics": None,
            }
            order.append(base_key)
        existing = grouped[base_key]
        known = {_normalize_url_key(source["url"]) for source in existing["sources"]}
        for source in sources:
            if _normalize_url_key(source["url"]) not in known:
                existing["sources"].append(source)
                known.add(_normalize_url_key(source["url"]))
            elif source.get("quality") and not existing["sources"][0].get("quality"):
                existing["sources"][0]["quality"] = source["quality"]
    tracks = [grouped[key] for key in order]
    tracks.sort(key=lambda item: item["position"])
    quality_order = {"64kbps": 64, "96kbps": 96, "112kbps": 112, "128kbps": 128, "192kbps": 192, "256kbps": 256, "320kbps": 320}
    for track in tracks:
        track["sources"].sort(key=lambda item: quality_order.get(str(item.get("quality") or ""), -1), reverse=True)
    return tracks


def parse_page(url: str, html_text: str, fallback_lastmod: str | None = None) -> dict:
    """Parse one musicbaran ``/music/...`` page into catalog-ready pieces."""
    html_text = html_text or ""
    title_match = re.search(r"<title[^>]*>(.*?)</title>", html_text, re.DOTALL | re.IGNORECASE)
    title_tag = plain_text(title_match.group(1) if title_match else "")
    path = urlparse(url).path.strip("/")
    slug = unquote(path.rsplit("/", 1)[-1]) if path else "index"
    if "404 not found" in title_tag.lower() or len(html_text) < 2000:
        return {"status": "skipped", "reason": "not-found", "url": url, "slug": slug}
    start = html_text.find("<article")
    if start >= 0:
        end = html_text.find("</article>", start)
        article = html_text[start:end] if end > start else html_text[start:]
    else:
        article = html_text
    body = _trim_related(article)
    header, h2_region, h3_html = _extract_header(article)
    h2_text = plain_text(h2_region)
    h3_text = plain_text(h3_html)
    h3_artist, h3_title = _split_h3(h3_text)
    desc_artist, desc_title = _parse_name_phrase(h2_text)
    tm_title_raw, lyrics = _extract_text_music(article)
    tm_artist, tm_title = _parse_name_phrase(tm_title_raw) if tm_title_raw else ("", "")
    artists = _extract_artists(header)
    # The site updates article:published_time when old posts are edited, so
    # the sitemap lastmod is a more faithful date when available.
    published = (
        _iso_or_none(fallback_lastmod)
        or _iso_or_none(_meta_content(html_text, "article:published_time"))
    )
    cover = _extract_cover(html_text, article)

    has_player_table = 'class="table_player"' in article
    is_album = bool(
        "دانلود آلبوم" in title_tag
        or "آلبوم" in h2_text
        or has_player_table
        or re.search(r"<strong>\s*دانلود\s+آلبوم", h2_region, re.IGNORECASE)
    )
    legacy_tracks: list[dict] | None = None
    if not is_album and not has_player_table and article.lower().count(".mp3") >= 2:
        # Legacy album posts predate the track table and are sometimes filed
        # like singles; two or more distinct track files reveal them.
        legacy_tracks = _parse_legacy_album_tracks(article, url)
        if len(legacy_tracks) >= 2:
            is_album = True

    if is_album:
        default_quality = quality_label(plain_text(article[:20000]))
        tracks = (
            _parse_album_rows(article, url, default_quality)
            if has_player_table
            else []
        )
        if not tracks:
            if legacy_tracks is None:
                legacy_tracks = _parse_legacy_album_tracks(article, url)
            tracks = legacy_tracks
        if not tracks:
            return {"status": "skipped", "reason": "no-audio", "url": url, "slug": slug, "kind": "album"}
        album_artist = desc_artist
        if not artists:
            if album_artist:
                artists = [{"name": album_artist, "slug": ""}]
            elif h3_artist:
                artists = [{"name": h3_artist, "slug": ""}]
        if not artists:
            return {"status": "skipped", "reason": "no-artist", "url": url, "slug": slug, "kind": "album"}
        tag_title = _extract_tag_title(h2_region)
        album_title = (
            tag_title
            or clean_legacy_album_title(desc_title)
            or h3_title
            or clean_title(title_tag)
            or slug
        )
        year_match = _YEAR_RE.search(plain_text(article))
        year = int(year_match.group(1)) if year_match else None
        if year is None and published:
            try:
                candidate = int(published[:4])
                year = candidate if 1900 <= candidate <= 2100 else None
            except ValueError:
                year = None
        return {
            "status": "ok",
            "kind": "album",
            "url": url,
            "slug": slug,
            "title": clean_title(album_title),
            "album_title": clean_title(album_title),
            "artists": artists,
            "cover": cover,
            "published": published,
            "release_year": year,
            "lyrics": None,
            "tracks": tracks,
        }

    sources = extract_sources(body, url)
    if not sources:
        is_video = bool(
            "music-cats=music-video" in html_text
            or "موزیک ویدیو" in title_tag
            or re.search(r'href=["\'][^"\']+\.(?:mp4|mkv|webm)', article, re.IGNORECASE)
        )
        return {
            "status": "skipped",
            "reason": "video" if is_video else "no-audio",
            "url": url,
            "slug": slug,
            "kind": "single",
        }
    tag_title = _extract_tag_title(h2_region)
    title = tag_title or desc_title or tm_title or h3_title or clean_title(title_tag) or slug
    if not artists:
        if desc_artist:
            artists = [{"name": desc_artist, "slug": ""}]
        elif tm_artist:
            artists = [{"name": tm_artist, "slug": ""}]
        elif h3_artist:
            artists = [{"name": h3_artist, "slug": ""}]
    if not artists:
        return {"status": "skipped", "reason": "no-artist", "url": url, "slug": slug, "kind": "single"}
    title = clean_title(title)
    if not title:
        return {"status": "skipped", "reason": "no-title", "url": url, "slug": slug, "kind": "single"}
    return {
        "status": "ok",
        "kind": "single",
        "url": url,
        "slug": slug,
        "title": title,
        "album_title": None,
        "artists": artists,
        "cover": cover,
        "published": published,
        "release_year": None,
        "lyrics": lyrics or None,
        "tracks": [
            {
                "position": 1,
                "title": title,
                "sources": sources,
                "lyrics": lyrics or None,
            }
        ],
    }


def _utc_now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def slug_from_link(link: str) -> str | None:
    parsed = urlparse(str(link or "").strip())
    path = parsed.path.strip("/")
    if not path.startswith("music/"):
        return None
    slug = unquote(path[len("music/"):].strip("/"))
    if not slug or "/" in slug:
        return None
    return slug


def _parse_sitemap_entries(xml: str) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for block in re.findall(r"<url\b[^>]*>(.*?)</url>", xml or "", re.DOTALL | re.IGNORECASE):
        loc = re.search(r"<loc>\s*(.*?)\s*</loc>", block, re.DOTALL | re.IGNORECASE)
        if not loc:
            continue
        lastmod = re.search(r"<lastmod>\s*(.*?)\s*</lastmod>", block, re.DOTALL | re.IGNORECASE)
        entries.append((_unescape(loc.group(1)).strip(), lastmod.group(1).strip() if lastmod else ""))
    return entries


def _music_sitemap_urls(index_xml: str) -> list[str]:
    locs = [_unescape(item).strip() for item in re.findall(r"<loc>\s*(.*?)\s*</loc>", index_xml or "", re.DOTALL | re.IGNORECASE)]
    music: list[str] = []
    for loc in locs:
        if re.search(r"/music-sitemap(?:\d+)?\.xml$", loc):
            if loc not in music:
                music.append(loc)

    def sort_key(url: str) -> tuple[int, str]:
        match = re.search(r"/music-sitemap(\d*)\.xml$", url)
        number = int(match.group(1)) if match and match.group(1) else 1
        return number, url

    return sorted(music, key=sort_key)


def load_slug_cache(out_dir: Path) -> dict:
    path = Path(out_dir) / SLUG_CACHE_NAME
    if not path.exists():
        return {"version": SLUG_CACHE_VERSION, "updated_at": "", "sitemaps": {}, "entries": {}}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or raw.get("version") != SLUG_CACHE_VERSION:
            raise ValueError("unsupported version")
        sitemaps = raw.get("sitemaps")
        entries = raw.get("entries")
        if not isinstance(entries, dict):
            entries = {}
        # Compact cache format: slug -> lastmod string.  Legacy dict entries
        # (slug -> {lastmod,...}) are still accepted and normalized.
        clean_entries: dict[str, str] = {}
        for slug, value in entries.items():
            slug = str(slug or "").strip()
            if not slug:
                continue
            if isinstance(value, dict):
                clean_entries[slug] = str(value.get("lastmod") or "")
            else:
                clean_entries[slug] = str(value or "")
        return {
            "version": SLUG_CACHE_VERSION,
            "updated_at": str(raw.get("updated_at") or ""),
            "sitemaps": sitemaps if isinstance(sitemaps, dict) else {},
            "entries": clean_entries,
        }
    except Exception:  # noqa: BLE001
        return {"version": SLUG_CACHE_VERSION, "updated_at": "", "sitemaps": {}, "entries": {}}


def save_slug_cache(out_dir: Path, cache: dict) -> None:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / SLUG_CACHE_NAME
    tmp = out_dir / (SLUG_CACHE_NAME + ".tmp")
    payload = {
        "version": SLUG_CACHE_VERSION,
        "updated_at": cache.get("updated_at") or "",
        "sitemaps": cache.get("sitemaps") or {},
        "entries": cache.get("entries") or {},
    }
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        encoding="utf-8",
    )
    tmp.replace(path)


def refresh_slugs(
    out_dir: Path,
    fetch_text,
    robots_allows,
    log,
) -> list[dict]:
    """Load the cached music sitemap list and refresh new/changed sitemap files.

    The first run fetches all ``music-sitemap*.xml`` files listed in
    ``sitemap.xml``. Later runs only fetch new sitemap files plus the newest
    existing one (which is the only one that keeps growing).
    """
    cache = load_slug_cache(out_dir)
    had_cache = bool(cache["entries"])
    try:
        if not robots_allows(SITEMAP_INDEX):
            raise RuntimeError("robots.txt disallows the sitemap index")
        index_xml = fetch_text(SITEMAP_INDEX)
        sitemap_urls = _music_sitemap_urls(index_xml)
        if not sitemap_urls:
            raise RuntimeError("sitemap index did not list any music-sitemap files")
    except Exception as error:  # noqa: BLE001
        if had_cache:
            log(f"warning: could not refresh musicbaran sitemap index ({error}); using cache")
            return _sorted_entries(cache)
        raise
    known = cache["sitemaps"]
    if not had_cache or not known:
        to_fetch = list(sitemap_urls)
    else:
        to_fetch = [url for url in sitemap_urls if url not in known]
        newest = sitemap_urls[-1]
        if newest not in to_fetch:
            to_fetch.append(newest)
    log(f"musicbaran sitemap: {len(sitemap_urls)} file(s), fetching {len(to_fetch)}")
    entries = cache["entries"]
    fetched = 0
    for sitemap_url in to_fetch:
        if not robots_allows(sitemap_url):
            log(f"warning: robots.txt disallows {sitemap_url}; skipping")
            continue
        xml = fetch_text(sitemap_url)
        parsed = _parse_sitemap_entries(xml)
        for link, lastmod in parsed:
            slug = slug_from_link(link)
            if not slug:
                continue
            previous = str(entries.get(slug) or "")
            if previous and previous > lastmod:
                lastmod = previous
            entries[slug] = lastmod
        known[sitemap_url] = len(parsed)
        fetched += 1
        if fetched % 10 == 0 or fetched == len(to_fetch):
            log(f"  musicbaran sitemap {fetched}/{len(to_fetch)} ({len(entries)} urls)")
    cache["updated_at"] = _utc_now_iso()
    save_slug_cache(out_dir, cache)
    return _sorted_entries(cache)


def _sorted_entries(cache: dict) -> list[dict]:
    entries = cache.get("entries") or {}
    result = [
        {
            "slug": str(slug),
            "link": f"{SITE}/music/{slug}/",
            "lastmod": str(lastmod or ""),
        }
        for slug, lastmod in entries.items()
        if slug
    ]
    result.sort(key=lambda item: (item.get("lastmod") or "", item.get("slug") or ""))
    return result


def load_state(out_dir: Path) -> dict:
    path = Path(out_dir) / STATE_FILE_NAME
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if (
                isinstance(raw, dict)
                and raw.get("version") == STATE_VERSION
                and isinstance(raw.get("processed"), dict)
            ):
                return raw
        except Exception:  # noqa: BLE001
            pass
    return {"version": STATE_VERSION, "processed": {}}


def save_state(out_dir: Path, state: dict) -> None:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / STATE_FILE_NAME
    tmp = out_dir / (STATE_FILE_NAME + ".tmp")
    tmp.write_text(
        json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        encoding="utf-8",
    )
    tmp.replace(path)


def select_candidates(entries: list[dict], processed: dict, limit: int) -> list[dict]:
    if limit <= 0:
        return []
    chosen: list[dict] = []
    for entry in reversed(entries):
        if entry["slug"] in processed:
            continue
        chosen.append(entry)
        if len(chosen) >= limit:
            break
    return chosen


def fetch_and_parse(entry: dict, fetch_text) -> dict:
    html_text = fetch_text(entry["link"])
    return parse_page(entry["link"], html_text, fallback_lastmod=entry.get("lastmod"))


