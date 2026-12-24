/// Persian text normalization, formatting and similarity helpers.
///
/// The same normalization pipeline is used for search indexing, search
/// queries and duplicate-title detection so that Arabic/Persian variants
/// (ي/ی، ك/ک، آ/ا، ZWNJ, diacritics, digits) match consistently.
abstract final class PersianText {
  static final RegExp _punctuation = RegExp(
    r"""[\u060C\u061B\u061F.,!?:;،؛؟"'`«»\(\)\[\]\{\}\-_/\\|+*=%…•·]""",
  );
  static final RegExp _whitespace = RegExp(r'\s+');
  static final RegExp _asciiDigits = RegExp(r'[0-9]');

  static const List<String> _persianDigits = [
    '۰',
    '۱',
    '۲',
    '۳',
    '۴',
    '۵',
    '۶',
    '۷',
    '۸',
    '۹',
  ];

  /// Normalizes text for storage in `normalized_*` columns and FTS indexes.
  static String normalize(String input) {
    if (input.isEmpty) return '';
    final buffer = StringBuffer();
    for (final rune in input.runes) {
      // Arabic diacritics (harakat), superscript alef and tatweel.
      if ((rune >= 0x064B && rune <= 0x065F) ||
          rune == 0x0670 ||
          rune == 0x0640) {
        continue;
      }
      // Zero-width characters, bidi marks and BOM: drop so "می‌روم" == "میروم".
      if (rune == 0x200B ||
          rune == 0x200C ||
          rune == 0x200D ||
          rune == 0x200E ||
          rune == 0x200F ||
          rune == 0x202A ||
          rune == 0x202B ||
          rune == 0x202C ||
          rune == 0x202D ||
          rune == 0x202E ||
          rune == 0x2060 ||
          rune == 0xFEFF ||
          rune == 0x061C) {
        continue;
      }
      final mapped = _mapRune(rune);
      if (mapped != null) {
        buffer.writeCharCode(mapped);
      } else {
        buffer.writeCharCode(rune);
      }
    }
    var result = buffer.toString().toLowerCase();
    result = result.replaceAll(_punctuation, ' ');
    result = result.replaceAll(_whitespace, ' ').trim();
    return result;
  }

  static int? _mapRune(int rune) {
    switch (rune) {
      // Arabic Yeh / Alef Maksura / Farsi Yeh variants -> Persian Yeh.
      case 0x064A:
      case 0x0649:
      case 0x06D2: // ے
      case 0x0626: // ئ
        return 0x06CC;
      // Arabic Kaf -> Persian Keheh.
      case 0x0643:
        return 0x06A9;
      // Teh Marbuta / Heh with Yeh above -> Heh.
      case 0x0629:
      case 0x06C0:
      case 0x06C1:
        return 0x0647;
      // Alef with hamza/madda/wasla -> bare Alef.
      case 0x0622:
      case 0x0623:
      case 0x0625:
      case 0x0671:
        return 0x0627;
      // Waw with hamza -> Waw.
      case 0x0624:
        return 0x0648;
    }
    // Arabic-Indic digits ٠..٩.
    if (rune >= 0x0660 && rune <= 0x0669) return 0x0030 + (rune - 0x0660);
    // Extended Arabic-Indic (Persian) digits ۰..۹.
    if (rune >= 0x06F0 && rune <= 0x06F9) return 0x0030 + (rune - 0x06F0);
    return null;
  }

  /// Aggressive key used for duplicate detection: normalized, no spaces.
  static String matchKey(String input) => normalize(input).replaceAll(' ', '');

  /// Levenshtein-based similarity in the range 0..1 on [matchKey] forms.
  static double similarity(String a, String b) {
    final x = matchKey(a).runes.toList();
    final y = matchKey(b).runes.toList();
    if (x.isEmpty && y.isEmpty) return 1;
    if (x.isEmpty || y.isEmpty) return 0;
    final maxLen = x.length > y.length ? x.length : y.length;
    final distance = _levenshtein(x, y);
    return (1 - distance / maxLen).clamp(0.0, 1.0);
  }

  /// True when two titles are likely the same song/artist name.
  static bool isSimilar(
    String a,
    String b, {
    double threshold = 0.8,
  }) {
    if (normalize(a).isEmpty || normalize(b).isEmpty) return false;
    if (matchKey(a) == matchKey(b)) return true;
    return similarity(a, b) >= threshold;
  }

  /// Groups items by similar title keys. Returns groups of original indexes.
  static List<List<int>> duplicateGroups(
    List<String> titles, {
    double threshold = 0.8,
  }) {
    final groups = <List<int>>[];
    final keys = <String>[];
    for (var i = 0; i < titles.length; i++) {
      var placed = false;
      for (var g = 0; g < groups.length; g++) {
        if (isSimilar(titles[i], keys[g], threshold: threshold)) {
          groups[g].add(i);
          placed = true;
          break;
        }
      }
      if (!placed) {
        groups.add([i]);
        keys.add(titles[i]);
      }
    }
    return groups;
  }

  static int _levenshtein(List<int> a, List<int> b) {
    var previous = List<int>.generate(b.length + 1, (i) => i);
    var current = List<int>.filled(b.length + 1, 0);
    for (var i = 1; i <= a.length; i++) {
      current[0] = i;
      for (var j = 1; j <= b.length; j++) {
        final cost = a[i - 1] == b[j - 1] ? 0 : 1;
        final deletion = previous[j] + 1;
        final insertion = current[j - 1] + 1;
        final substitution = previous[j - 1] + cost;
        var best = deletion < insertion ? deletion : insertion;
        if (substitution < best) best = substitution;
        current[j] = best;
      }
      final tmp = previous;
      previous = current;
      current = tmp;
    }
    return previous[b.length];
  }

  /// Converts ASCII digits in [input] to Persian digits.
  static String toPersianDigits(Object? input) {
    final text = input?.toString() ?? '';
    return text.replaceAllMapped(
      _asciiDigits,
      (m) => _persianDigits[int.parse(m.group(0)!)],
    );
  }

  /// Formats a duration as `m:ss` (or `h:mm:ss`) using Persian digits.
  static String formatDuration(int totalSeconds) {
    final seconds = totalSeconds < 0 ? 0 : totalSeconds;
    final h = seconds ~/ 3600;
    final m = (seconds % 3600) ~/ 60;
    final s = seconds % 60;
    final mm = h > 0 ? m.toString().padLeft(2, '0') : m.toString();
    final ss = s.toString().padLeft(2, '0');
    final raw = h > 0 ? '$h:$mm:$ss' : '$mm:$ss';
    return toPersianDigits(raw);
  }

  static String formatDurationOf(Duration duration) =>
      formatDuration(duration.inSeconds < 0 ? 0 : duration.inSeconds);

  /// Human friendly Persian relative time without external localization data.
  static String formatRelativeTime(DateTime time, {DateTime? now}) {
    final reference = (now ?? DateTime.now()).toUtc();
    final target = time.toUtc();
    final diff = reference.difference(target);
    if (diff.isNegative) return 'هم‌اکنون';
    if (diff.inSeconds < 60) return 'هم‌اکنون';
    if (diff.inMinutes < 60) {
      return '${toPersianDigits(diff.inMinutes)} دقیقه پیش';
    }
    if (diff.inHours < 24) {
      return '${toPersianDigits(diff.inHours)} ساعت پیش';
    }
    if (diff.inDays == 1) return 'دیروز';
    if (diff.inDays < 30) {
      return '${toPersianDigits(diff.inDays)} روز پیش';
    }
    if (diff.inDays < 365) {
      return '${toPersianDigits(diff.inDays ~/ 30)} ماه پیش';
    }
    return toPersianDigits(
      '${diff.inDays ~/ 365} سال پیش',
    );
  }

  static String _formatUnit(double value, String unit) {
    final rounded = value.roundToDouble();
    final number = (value - rounded).abs() < 0.05
        ? rounded.toStringAsFixed(0)
        : value.toStringAsFixed(1);
    return '${toPersianDigits(number)} $unit';
  }

  /// Formats a byte count in Persian (بایت، کیلوبایت، مگابایت، گیگابایت).
  static String formatBytes(int bytes) {
    if (bytes < 1024) return '${toPersianDigits(bytes)} بایت';
    final kb = bytes / 1024;
    if (kb < 1024) return _formatUnit(kb, 'کیلوبایت');
    final mb = kb / 1024;
    if (mb < 1024) return _formatUnit(mb, 'مگابایت');
    return _formatUnit(mb / 1024, 'گیگابایت');
  }

  /// Converts a number to Persian digits with thousand separators.
  static String formatCount(int value) {
    final raw = value.toString();
    final buffer = StringBuffer();
    for (var i = 0; i < raw.length; i++) {
      if (i > 0 && (raw.length - i) % 3 == 0) buffer.write('٬');
      buffer.write(raw[i]);
    }
    return toPersianDigits(buffer.toString());
  }
}
