/// Availability of a source link for a track.
///
/// The mere existence of a URL never implies playability; availability stays
/// [unknown] until a source adapter verifies it.
enum AvailabilityStatus {
  unknown('unknown', 'نامشخص'),
  available('available', 'در دسترس'),
  unavailable('unavailable', 'در دسترس نیست'),
  geoRestricted('geo_restricted', 'محدودیت جغرافیایی'),
  loginRequired('login_required', 'نیازمند ورود'),
  drmProtected('drm_protected', 'محافظت‌شده با DRM'),
  rateLimited('rate_limited', 'محدودیت تعداد درخواست');

  const AvailabilityStatus(this.value, this.label);

  final String value;
  final String label;

  bool get isPlayable => this == AvailabilityStatus.available;

  static AvailabilityStatus fromJson(Object? raw) {
    if (raw is! String) return AvailabilityStatus.unknown;
    switch (raw.trim().toLowerCase()) {
      case 'available':
      case 'ok':
      case 'playable':
        return AvailabilityStatus.available;
      case 'unavailable':
      case 'broken':
      case 'not_found':
        return AvailabilityStatus.unavailable;
      case 'geo_restricted':
      case 'geo_blocked':
      case 'region_locked':
        return AvailabilityStatus.geoRestricted;
      case 'login_required':
      case 'auth_required':
        return AvailabilityStatus.loginRequired;
      case 'drm_protected':
      case 'drm':
        return AvailabilityStatus.drmProtected;
      case 'rate_limited':
      case 'rate_limit':
        return AvailabilityStatus.rateLimited;
      default:
        return AvailabilityStatus.unknown;
    }
  }
}

/// Lifecycle of a track in the audio archive (e.g. Bale channel).
enum ArchiveStatus {
  metadataOnly('metadata_only', 'فقط اطلاعات'),
  external('external', 'منبع خارجی'),
  archivePending('archive_pending', 'در انتظار آرشیو'),
  archived('archived', 'آرشیو شده'),
  failed('failed', 'ناموفق'),
  removed('removed', 'حذف شده');

  const ArchiveStatus(this.value, this.label);

  final String value;
  final String label;

  static ArchiveStatus fromJson(Object? raw) {
    if (raw is! String) return ArchiveStatus.metadataOnly;
    for (final status in ArchiveStatus.values) {
      if (status.value == raw.trim().toLowerCase()) return status;
    }
    return ArchiveStatus.metadataOnly;
  }
}

/// State of a cover image reference.
enum CoverStatus {
  external('external'),
  archived('archived'),
  missing('missing'),
  unknown('unknown');

  const CoverStatus(this.value);

  final String value;

  static CoverStatus fromJson(Object? raw) {
    if (raw is! String) return CoverStatus.unknown;
    for (final status in CoverStatus.values) {
      if (status.value == raw.trim().toLowerCase()) return status;
    }
    return CoverStatus.unknown;
  }
}

/// State of a local download record.
enum DownloadStatus {
  pending('pending', 'در انتظار'),
  downloading('downloading', 'در حال دانلود'),
  completed('completed', 'دانلود شده'),
  failed('failed', 'ناموفق');

  const DownloadStatus(this.value, this.label);

  final String value;
  final String label;

  static DownloadStatus fromJson(Object? raw) {
    if (raw is! String) return DownloadStatus.pending;
    for (final status in DownloadStatus.values) {
      if (status.value == raw.trim().toLowerCase()) return status;
    }
    return DownloadStatus.pending;
  }
}
