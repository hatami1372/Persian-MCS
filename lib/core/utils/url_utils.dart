/// URL validation and sanitization helpers.
///
/// Only absolute `http`/`https` URLs with a host are accepted; anything else
/// (`javascript:`, `file:`, `data:`, relative paths, ...) is rejected.
abstract final class UrlUtils {
  static Uri? tryParseHttpUrl(String? value, {bool httpsOnly = false}) {
    if (value == null) return null;
    final trimmed = value.trim();
    if (trimmed.isEmpty) return null;
    final uri = Uri.tryParse(trimmed);
    if (uri == null || !uri.hasScheme || uri.host.isEmpty) return null;
    final scheme = uri.scheme.toLowerCase();
    if (scheme != 'http' && scheme != 'https') return null;
    if (httpsOnly && scheme != 'https') return null;
    return uri;
  }

  static bool isHttpUrl(String? value, {bool httpsOnly = false}) =>
      tryParseHttpUrl(value, httpsOnly: httpsOnly) != null;

  static String? sanitizeHttpUrl(String? value, {bool httpsOnly = false}) =>
      tryParseHttpUrl(value, httpsOnly: httpsOnly)?.toString();
}

/// Redacts secrets from log lines before they are printed.
abstract final class LogSanitizer {
  static final RegExp _authorization = RegExp(
    r'''(authorization\s*[:=]\s*)(?:bearer\s+|token\s+|bot\s+)?[^\s,;"']+''',
    caseSensitive: false,
  );
  static final RegExp _keyValueSecret = RegExp(
    r'''((?:token|access_token|api_key|apikey|password|secret|pat)\s*[:=]\s*)[^\s&,;"']+''',
    caseSensitive: false,
  );
  static final RegExp _bearer = RegExp(
    r'(bearer|bot)\s+[A-Za-z0-9._\-:]+',
    caseSensitive: false,
  );
  static final RegExp _telegramBotToken = RegExp(r'\b\d{6,12}:[A-Za-z0-9_\-]{30,}\b');

  static String sanitize(String message) {
    return message
        .replaceAllMapped(_authorization, (m) => '${m[1]}[REDACTED]')
        .replaceAllMapped(_keyValueSecret, (m) => '${m[1]}[REDACTED]')
        .replaceAllMapped(_bearer, (m) => '${m[1]} [REDACTED]')
        .replaceAll('[REDACTED]', '[REDACTED]')
        .replaceAllMapped(_telegramBotToken, (_) => '[REDACTED]');
  }
}
