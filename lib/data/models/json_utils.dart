import 'dart:convert';

/// Strict, explicit JSON readers used by all data models.
///
/// Every malformed field throws a [FormatException] with a clear message so
/// that a bad remote payload never becomes a half-parsed model.
Map<String, dynamic> readMap(Object? value, String field) {
  if (value is Map<String, dynamic>) return value;
  if (value is Map) return value.cast<String, dynamic>();
  throw FormatException('فیلد «$field» باید یک شیء JSON باشد.');
}

List<dynamic> readList(Object? value, String field) {
  if (value is List) return value;
  throw FormatException('فیلد «$field» باید یک آرایه JSON باشد.');
}

String readRequiredString(Map<String, dynamic> json, String key) {
  final value = json[key];
  if (value is String && value.trim().isNotEmpty) return value.trim();
  if (value is num) return value.toString();
  throw FormatException('فیلد «$key» الزامی است و باید متن غیرخالی باشد.');
}

String? readOptionalString(Map<String, dynamic> json, String key) {
  final value = json[key];
  if (value == null) return null;
  if (value is String) {
    final trimmed = value.trim();
    return trimmed.isEmpty ? null : trimmed;
  }
  if (value is num || value is bool) return value.toString();
  throw FormatException('فیلد «$key» باید متن باشد.');
}

int? readOptionalInt(Map<String, dynamic> json, String key) {
  final value = json[key];
  if (value == null) return null;
  if (value is int) return value;
  if (value is num) return value.toInt();
  if (value is String) {
    final parsed = int.tryParse(value.trim());
    if (parsed != null) return parsed;
  }
  throw FormatException('فیلد «$key» باید عدد صحیح باشد.');
}

int readInt(Map<String, dynamic> json, String key, {int fallback = 0}) =>
    readOptionalInt(json, key) ?? fallback;

bool readBool(Map<String, dynamic> json, String key, {bool fallback = false}) {
  final value = json[key];
  if (value == null) return fallback;
  if (value is bool) return value;
  if (value is String) {
    final lowered = value.trim().toLowerCase();
    if (lowered == 'true' || lowered == '1') return true;
    if (lowered == 'false' || lowered == '0') return false;
  }
  if (value is num) return value != 0;
  throw FormatException('فیلد «$key» باید مقدار بولی باشد.');
}

List<String> readStringList(
  Map<String, dynamic> json,
  String key, {
  List<String> fallback = const [],
}) {
  final value = json[key];
  if (value == null) return fallback;
  final list = readList(value, key);
  final result = <String>[];
  for (final item in list) {
    if (item is String && item.trim().isNotEmpty) {
      result.add(item.trim());
    } else if (item is num) {
      result.add(item.toString());
    } else {
      throw FormatException('اعضای فیلد «$key» باید متن باشند.');
    }
  }
  return result;
}

DateTime? readOptionalDateTime(Map<String, dynamic> json, String key) {
  final value = json[key];
  if (value == null) return null;
  if (value is String) {
    final parsed = DateTime.tryParse(value.trim());
    if (parsed != null) return parsed.toUtc();
  }
  throw FormatException('فیلد «$key» باید تاریخ ISO-8601 معتبر باشد.');
}

DateTime readDateTime(
  Map<String, dynamic> json,
  String key, {
  DateTime? fallback,
}) {
  final parsed = readOptionalDateTime(json, key);
  if (parsed != null) return parsed;
  if (fallback != null) return fallback.toUtc();
  throw FormatException('فیلد «$key» الزامی است.');
}

/// Decodes a JSON-encoded list of strings; returns empty on any corruption.
List<String> decodeJsonStringList(String raw) {
  try {
    final decoded = jsonDecode(raw);
    if (decoded is List) {
      return decoded
          .whereType<Object>()
          .map((e) => e.toString())
          .where((e) => e.isNotEmpty)
          .toList(growable: false);
    }
  } catch (_) {
    // Fall through to empty list.
  }
  return const [];
}
