// Validates the generated catalog files with the app's real, strict models.
//
// Usage (from the repo root, Flutter SDK on PATH):
//   dart run tool/validate_catalog.dart [catalog/index.json]
//
// Exits non-zero on any structural or policy violation so CI can block a bad
// catalog before it is committed or published.
import 'dart:convert';
import 'dart:io';

import 'package:persian_music_cloud/core/utils/url_utils.dart';
import 'package:persian_music_cloud/data/models/catalog_snapshot.dart';

const _maxCatalogBytes = 10 * 1024 * 1024;
const _maxCatalogTracks = 150000;
const _maxCatalogDocuments = 200;

void main(List<String> args) {
  final indexPath = args.isNotEmpty ? args.first : 'catalog/index.json';
  final indexFile = File(indexPath);
  if (!indexFile.existsSync()) {
    _fail('index file not found: $indexPath');
  }

  final Map<String, dynamic> index;
  try {
    index = (jsonDecode(indexFile.readAsStringSync()) as Map).cast<String, dynamic>();
  } on FormatException catch (error) {
    _fail('index is not valid JSON: $error');
  }

  final rawCatalogs = index['catalogs'];
  if (rawCatalogs is! List || rawCatalogs.isEmpty) {
    _fail('index has no catalogs[] entries');
  }
  for (final entry in rawCatalogs) {
    final url = Uri.tryParse('$entry');
    if (url == null || url.scheme != 'https' || url.host.isEmpty) {
      _fail('catalog URL is not HTTPS: $entry');
    }
  }

  final catalogPaths = rawCatalogs
      .map((entry) => _resolveCatalogPath(indexFile.parent, '$entry'))
      .toList(growable: false);

  var totalTracks = 0;
  var totalArtists = 0;
  for (final path in catalogPaths) {
    final file = File(path);
    if (!file.existsSync()) {
      _fail('catalog document not found: $path');
    }
    final size = file.lengthSync();
    if (size > _maxCatalogBytes) {
      _fail('$path is larger than the 10 MiB app limit');
    }

    final Object? decoded;
    try {
      decoded = jsonDecode(file.readAsStringSync());
    } on FormatException catch (error) {
      _fail('$path is not valid JSON: $error');
    }
    if (decoded is! Map) {
      _fail('$path is not a JSON object');
    }

    final CatalogSnapshot snapshot;
    try {
      snapshot = CatalogSnapshot.fromJson((decoded).cast<String, dynamic>());
    } on FormatException catch (error) {
      _fail('$path violates the app model: ${error.message}');
    }

    if (snapshot.tracks.isEmpty) {
      _fail('$path has no tracks');
    }

    final artistIds = snapshot.artists.map((artist) => artist.id).toSet();
    final albumIds = snapshot.albums.map((album) => album.id).toSet();
    final genreIds = snapshot.genres.map((genre) => genre.id).toSet();
    for (final album in snapshot.albums) {
      for (final artistId in album.artistIds) {
        if (!artistIds.contains(artistId)) {
          _fail('$path: album ${album.id} references unknown artist $artistId');
        }
      }
      for (final genreId in album.genreIds) {
        if (!genreIds.contains(genreId)) {
          _fail('$path: album ${album.id} references unknown genre $genreId');
        }
      }
    }
    for (final track in snapshot.tracks) {
      for (final artistId in track.artistIds) {
        if (!artistIds.contains(artistId)) {
          _fail('$path: track ${track.id} references unknown artist $artistId');
        }
      }
      for (final genreId in track.genreIds) {
        if (!genreIds.contains(genreId)) {
          _fail('$path: track ${track.id} references unknown genre $genreId');
        }
      }
      final albumId = track.albumId;
      if (albumId != null && !albumIds.contains(albumId)) {
        _fail('$path: track ${track.id} references unknown album $albumId');
      }
      if (track.sources.isEmpty) {
        _fail('$path: track ${track.id} has no sources');
      }
      for (final source in track.sources) {
        if (UrlUtils.tryParseHttpUrl(source.url, httpsOnly: true) == null) {
          _fail('$path: track ${track.id} has a non-HTTPS source URL');
        }
        if (source.sourceId.startsWith('bale')) {
          _fail('$path: track ${track.id} uses a reserved bale source id');
        }
      }
      final url = Uri.tryParse(track.id);
      if (track.id.isEmpty || (url != null && url.scheme.isNotEmpty)) {
        _fail('$path: track id must be a permanent opaque id, not a URL');
      }
    }

    totalTracks += snapshot.tracks.length;
    totalArtists += snapshot.artists.length;
    stdout.writeln(
      '$path: ${snapshot.tracks.length} tracks, ${snapshot.artists.length} artists, '
      '${snapshot.genres.length} genres — OK',
    );
  }

  if (totalTracks > _maxCatalogTracks) {
    _fail('catalog has $totalTracks tracks; app limit is $_maxCatalogTracks');
  }
  if (catalogPaths.length > _maxCatalogDocuments) {
    _fail(
      'index lists ${catalogPaths.length} catalogs; app limit is '
      '$_maxCatalogDocuments',
    );
  }

  stdout.writeln('catalog valid: $totalTracks tracks, $totalArtists artists');
}

String _resolveCatalogPath(Directory indexDir, String url) {
  final uri = Uri.parse(url);
  // raw.githubusercontent.com/{owner}/{repo}/{branch}/{path...} maps to the
  // repo-relative {path...}.
  final segments = uri.pathSegments.where((segment) => segment.isNotEmpty).toList();
  if (uri.host == 'raw.githubusercontent.com' && segments.length >= 4) {
    return segments.sublist(3).join('/');
  }
  // Local file or any other URL: use the last segment next to the index.
  return '${indexDir.path}/${segments.last}';
}

Never _fail(String message) {
  stderr.writeln('catalog invalid: $message');
  exit(1);
}
