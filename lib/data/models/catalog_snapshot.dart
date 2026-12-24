import 'package:meta/meta.dart';

import 'album.dart';
import 'artist.dart';
import 'genre.dart';
import 'json_utils.dart';
import 'track.dart';

/// A playlist defined inside a catalog payload (used for demo seeding).
@immutable
class SeedPlaylist {
  const SeedPlaylist({
    required this.name,
    this.description = '',
    this.trackIds = const [],
  });

  final String name;
  final String description;
  final List<String> trackIds;

  factory SeedPlaylist.fromJson(Map<String, dynamic> json) => SeedPlaylist(
    name: readRequiredString(json, 'name'),
    description: readOptionalString(json, 'description') ?? '',
    trackIds: readStringList(json, 'track_ids'),
  );
}

/// A complete, validated catalog payload (indexes / demo asset / future sync).
@immutable
class CatalogSnapshot {
  const CatalogSnapshot({
    this.artists = const [],
    this.albums = const [],
    this.genres = const [],
    this.tracks = const [],
    this.playlists = const [],
  });

  final List<Artist> artists;
  final List<Album> albums;
  final List<Genre> genres;
  final List<Track> tracks;
  final List<SeedPlaylist> playlists;

  factory CatalogSnapshot.fromJson(Map<String, dynamic> json) {
    List<T> parseList<T>(String key, T Function(Map<String, dynamic>) parse) {
      if (json[key] == null) return const [];
      return readList(json[key], key)
          .map((item) => parse(readMap(item, '$key[]')))
          .toList(growable: false);
    }

    return CatalogSnapshot(
      artists: parseList('artists', Artist.fromJson),
      albums: parseList('albums', Album.fromJson),
      genres: parseList('genres', Genre.fromJson),
      tracks: parseList('tracks', Track.fromJson),
      playlists: parseList('playlists', SeedPlaylist.fromJson),
    );
  }
}
