import 'package:meta/meta.dart';

import '../../core/utils/persian_text.dart';
import 'json_utils.dart';
import 'track.dart';

/// A music album.
@immutable
class Album {
  const Album({
    required this.id,
    required this.title,
    required this.normalizedTitle,
    this.artistIds = const [],
    this.artistNames = const [],
    this.releaseYear,
    this.cover = const CoverInfo(),
    this.genreIds = const [],
    required this.createdAt,
    required this.updatedAt,
  });

  final String id;
  final String title;
  final String normalizedTitle;
  final List<String> artistIds;

  /// Display names resolved from the artists table (not part of raw JSON).
  final List<String> artistNames;
  final int? releaseYear;
  final CoverInfo cover;
  final List<String> genreIds;
  final DateTime createdAt;
  final DateTime updatedAt;

  String get artistNamesLabel =>
      artistNames.isEmpty ? 'خواننده نامشخص' : artistNames.join('، ');

  factory Album.fromJson(Map<String, dynamic> json) {
    final now = DateTime.now().toUtc();
    final title = readRequiredString(json, 'title');
    final year = readOptionalInt(json, 'release_year');
    if (year != null && (year < 1900 || year > 2100)) {
      throw const FormatException('سال انتشار آلبوم معتبر نیست.');
    }
    return Album(
      id: readRequiredString(json, 'album_id'),
      title: title,
      normalizedTitle:
          readOptionalString(json, 'normalized_title') ??
          PersianText.normalize(title),
      artistIds: readStringList(json, 'artist_ids'),
      releaseYear: year,
      cover: json['cover'] == null
          ? const CoverInfo()
          : CoverInfo.fromJson(readMap(json['cover'], 'cover')),
      genreIds: readStringList(json, 'genre_ids'),
      createdAt: readDateTime(json, 'created_at', fallback: now),
      updatedAt: readDateTime(json, 'updated_at', fallback: now),
    );
  }

  Map<String, dynamic> toJson() => {
    'album_id': id,
    'title': title,
    'normalized_title': normalizedTitle,
    'artist_ids': artistIds,
    'release_year': releaseYear,
    'cover': cover.toJson(),
    'genre_ids': genreIds,
    'created_at': createdAt.toUtc().toIso8601String(),
    'updated_at': updatedAt.toUtc().toIso8601String(),
  };
}
