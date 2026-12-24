bool canViewAdminAnalytics(String? role) {
  return role == 'super_admin';
}

Map<String, String> buildBusinessSuspensionPayload({
  required bool suspend,
  required String reason,
}) {
  final normalizedReason = reason.trim();

  if (normalizedReason.isEmpty) {
    throw ArgumentError('A reason is required.');
  }

  if (normalizedReason.length > 5000) {
    throw ArgumentError('The reason cannot exceed 5,000 characters.');
  }

  return {suspend ? 'reason' : 'unsuspension_reason': normalizedReason};
}
