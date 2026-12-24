import 'package:meta/meta.dart';

import '../../core/utils/persian_text.dart';
import 'json_utils.dart';

/// A music genre / category (پاپ، سنتی، بیکلام، ...).
@immutable
class Genre {
  const Genre({
    required this.id,
    required this.name,
    required this.normalizedName,
  });

  final String id;
  final String name;
  final String normalizedName;

  factory Genre.fromJson(Map<String, dynamic> json) {
    final name = readRequiredString(json, 'name');
    return Genre(
      id: readRequiredString(json, 'genre_id'),
      name: name,
      normalizedName:
          readOptionalString(json, 'normalized_name') ??
          PersianText.normalize(name),
    );
  }

  Map<String, dynamic> toJson() => {
    'genre_id': id,
    'name': name,
    'normalized_name': normalizedName,
  };
}
