import 'package:meta/meta.dart';

import '../../core/utils/persian_text.dart';
import '../../core/utils/url_utils.dart';
import 'enums.dart';
import 'json_utils.dart';

/// Cover image metadata. [url] is always a sanitized http(s) URL or null.
@immutable
class CoverInfo {
  const CoverInfo({
    this.url,
    this.host,
    this.status = CoverStatus.unknown,
  });

  final String? url;
  final String? host;
  final CoverStatus status;

  bool get hasUrl => url != null;

  factory CoverInfo.fromJson(Map<String, dynamic> json) {
    final safeUrl = UrlUtils.sanitizeHttpUrl(readOptionalString(json, 'url'));
    final host =
        readOptionalString(json, 'host') ??
        (safeUrl == null ? null : Uri.parse(safeUrl).host);
    return CoverInfo(
      url: safeUrl,
      host: host,
      status: CoverStatus.fromJson(json['status']),
    );
  }

  Map<String, dynamic> toJson() => {
    'url': url,
    'host': host,
    'status': status.value,
  };
}

/// A reference to a track on an external music source.
///
/// [url] is validated to be an absolute http(s) URL. Invalid entries are
/// rejected with a [FormatException].
@immutable
class SourceRef {
  const SourceRef({
    required this.sourceId,
    required this.url,
    this.availability = AvailabilityStatus.unknown,
    this.declaredQuality,
  });

  final String sourceId;
  final String url;
  final AvailabilityStatus availability;

  /// Quality as declared by the source; never upgraded locally.
  final String? declaredQuality;

  SourceRef copyWith({AvailabilityStatus? availability}) => SourceRef(
    sourceId: sourceId,
    url: url,
    availability: availability ?? this.availability,
    declaredQuality: declaredQuality,
  );

  factory SourceRef.fromJson(Map<String, dynamic> json) {
    final sourceId = readRequiredString(json, 'source_id');
    final rawUrl = readRequiredString(json, 'url');
    final uri = UrlUtils.tryParseHttpUrl(rawUrl);
    if (uri == null) {
      throw FormatException('نشانی منبع «$sourceId» معتبر نیست.');
    }
    return SourceRef(
      sourceId: sourceId,
      url: uri.toString(),
      availability: AvailabilityStatus.fromJson(json['availability']),
      declaredQuality: readOptionalString(json, 'quality'),
    );
  }

  Map<String, dynamic> toJson() => {
    'source_id': sourceId,
    'url': url,
    'availability': availability.value,
    if (declaredQuality != null) 'quality': declaredQuality,
  };
}

/// Bale archive reference for a track.
///
/// A Bale file/message id is NOT a permanent direct URL and must not be
/// treated as one.
@immutable
class BaleInfo {
  const BaleInfo({
    this.channelId,
    this.messageId,
    this.fileId,
    this.quality,
  });

  final String? channelId;
  final int? messageId;
  final String? fileId;

  /// Real quality of the archived file, e.g. `128kbps`. Never fabricated.
  final String? quality;

  bool get isLinked => messageId != null || fileId != null;

  factory BaleInfo.fromJson(Map<String, dynamic> json) => BaleInfo(
    channelId: readOptionalString(json, 'channel_id'),
    messageId: readOptionalInt(json, 'message_id'),
    fileId: readOptionalString(json, 'file_id'),
    quality: readOptionalString(json, 'quality'),
  );

  Map<String, dynamic> toJson() => {
    'channel_id': channelId,
    'message_id': messageId,
    'file_id': fileId,
    'quality': quality,
  };
}

/// Archive metadata block of a [Track].
@immutable
class ArchiveInfo {
  const ArchiveInfo({
    this.metadataRegistered = true,
    this.status = ArchiveStatus.metadataOnly,
    this.bale = const BaleInfo(),
  });

  final bool metadataRegistered;
  final ArchiveStatus status;
  final BaleInfo bale;

  factory ArchiveInfo.fromJson(Map<String, dynamic> json) => ArchiveInfo(
    metadataRegistered: readBool(
      json,
      'metadata_registered',
      fallback: true,
    ),
    status: ArchiveStatus.fromJson(json['audio_archive_status']),
    bale: json['bale'] == null
        ? const BaleInfo()
        : BaleInfo.fromJson(readMap(json['bale'], 'archive.bale')),
  );

  Map<String, dynamic> toJson() => {
    'metadata_registered': metadataRegistered,
    'audio_archive_status': status.value,
    'bale': bale.toJson(),
  };
}

/// Core music track entity.
///
/// The [id] is permanent and opaque; it is never derived from [title] or a
/// file name. Additional fields (e.g. [lyrics]) are backward compatible.
@immutable
class Track {
  const Track({
    required this.id,
    required this.title,
    required this.normalizedTitle,
    this.artistIds = const [],
    this.artistNames = const [],
    this.albumId,
    this.albumTitle,
    this.genreIds = const [],
    this.language = 'fa',
    this.durationSeconds = 0,
    this.cover = const CoverInfo(),
    this.sources = const [],
    this.archive = const ArchiveInfo(),
    this.lyrics,
    required this.createdAt,
    required this.updatedAt,
  });

  final String id;
  final String title;
  final String normalizedTitle;
  final List<String> artistIds;

  /// Display names resolved from the artists table (not part of raw JSON).
  final List<String> artistNames;
  final String? albumId;
  final String? albumTitle;
  final List<String> genreIds;
  final String language;
  final int durationSeconds;
  final CoverInfo cover;
  final List<SourceRef> sources;
  final ArchiveInfo archive;
  final String? lyrics;
  final DateTime createdAt;
  final DateTime updatedAt;

  String get primaryArtistName =>
      artistNames.isNotEmpty ? artistNames.first : 'خواننده نامشخص';

  String? get primaryArtistId => artistIds.isEmpty ? null : artistIds.first;

  String get artistNamesLabel =>
      artistNames.isEmpty ? 'خواننده نامشخص' : artistNames.join('، ');

  bool get hasLyrics => lyrics != null && lyrics!.trim().isNotEmpty;

  Track copyWith({
    String? title,
    String? normalizedTitle,
    List<String>? artistIds,
    List<String>? artistNames,
    String? albumId,
    String? albumTitle,
    List<String>? genreIds,
    String? language,
    int? durationSeconds,
    CoverInfo? cover,
    List<SourceRef>? sources,
    ArchiveInfo? archive,
    String? lyrics,
    DateTime? createdAt,
    DateTime? updatedAt,
  }) {
    final nextTitle = title ?? this.title;
    return Track(
      id: id,
      title: nextTitle,
      normalizedTitle:
          normalizedTitle ??
          (title == null ? this.normalizedTitle : PersianText.normalize(nextTitle)),
      artistIds: artistIds ?? this.artistIds,
      artistNames: artistNames ?? this.artistNames,
      albumId: albumId ?? this.albumId,
      albumTitle: albumTitle ?? this.albumTitle,
      genreIds: genreIds ?? this.genreIds,
      language: language ?? this.language,
      durationSeconds: durationSeconds ?? this.durationSeconds,
      cover: cover ?? this.cover,
      sources: sources ?? this.sources,
      archive: archive ?? this.archive,
      lyrics: lyrics ?? this.lyrics,
      createdAt: createdAt ?? this.createdAt,
      updatedAt: updatedAt ?? this.updatedAt,
    );
  }

  factory Track.fromJson(Map<String, dynamic> json) {
    final id = readRequiredString(json, 'track_id');
    final title = readRequiredString(json, 'title');
    final duration = readInt(json, 'duration_seconds');
    if (duration < 0) {
      throw const FormatException('مدت زمان آهنگ نمی‌تواند منفی باشد.');
    }
    final sources = <SourceRef>[];
    if (json['sources'] != null) {
      final list = readList(json['sources'], 'sources');
      for (final item in list) {
        try {
          sources.add(SourceRef.fromJson(readMap(item, 'sources[]')));
        } on FormatException {
          // Invalid / unsafe source URLs are dropped instead of trusted.
          continue;
        }
      }
    }
    final now = DateTime.now().toUtc();
    return Track(
      id: id,
      title: title,
      normalizedTitle:
          readOptionalString(json, 'normalized_title') ??
          PersianText.normalize(title),
      artistIds: readStringList(json, 'artist_ids'),
      albumId: readOptionalString(json, 'album_id'),
      genreIds: readStringList(json, 'genre_ids'),
      language: readOptionalString(json, 'language') ?? 'fa',
      durationSeconds: duration,
      cover: json['cover'] == null
          ? const CoverInfo()
          : CoverInfo.fromJson(readMap(json['cover'], 'cover')),
      sources: List.unmodifiable(sources),
      archive: json['archive'] == null
          ? const ArchiveInfo()
          : ArchiveInfo.fromJson(readMap(json['archive'], 'archive')),
      lyrics: readOptionalString(json, 'lyrics'),
      createdAt: readDateTime(json, 'created_at', fallback: now),
      updatedAt: readDateTime(json, 'updated_at', fallback: now),
    );
  }

  Map<String, dynamic> toJson() => {
    'track_id': id,
    'title': title,
    'normalized_title': normalizedTitle,
    'artist_ids': artistIds,
    'album_id': albumId,
    'genre_ids': genreIds,
    'language': language,
    'duration_seconds': durationSeconds,
    'cover': cover.toJson(),
    'sources': sources.map((s) => s.toJson()).toList(),
    'archive': archive.toJson(),
    if (lyrics != null) 'lyrics': lyrics,
    'created_at': createdAt.toUtc().toIso8601String(),
    'updated_at': updatedAt.toUtc().toIso8601String(),
  };
}
