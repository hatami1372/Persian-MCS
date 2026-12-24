import 'package:meta/meta.dart';

import '../../core/utils/persian_text.dart';
import '../../core/utils/url_utils.dart';
import 'json_utils.dart';

/// A singer, band or composer.
@immutable
class Artist {
  const Artist({
    required this.id,
    required this.name,
    required this.normalizedName,
    this.bio,
    this.imageUrl,
    required this.createdAt,
    required this.updatedAt,
  });

  final String id;
  final String name;
  final String normalizedName;
  final String? bio;
  final String? imageUrl;
  final DateTime createdAt;
  final DateTime updatedAt;

  factory Artist.fromJson(Map<String, dynamic> json) {
    final now = DateTime.now().toUtc();
    final name = readRequiredString(json, 'name');
    return Artist(
      id: readRequiredString(json, 'artist_id'),
      name: name,
      normalizedName:
          readOptionalString(json, 'normalized_name') ??
          PersianText.normalize(name),
      bio: readOptionalString(json, 'bio'),
      imageUrl: UrlUtils.sanitizeHttpUrl(readOptionalString(json, 'image_url')),
      createdAt: readDateTime(json, 'created_at', fallback: now),
      updatedAt: readDateTime(json, 'updated_at', fallback: now),
    );
  }

  Map<String, dynamic> toJson() => {
    'artist_id': id,
    'name': name,
    'normalized_name': normalizedName,
    'bio': bio,
    'image_url': imageUrl,
    'created_at': createdAt.toUtc().toIso8601String(),
    'updated_at': updatedAt.toUtc().toIso8601String(),
  };
}
