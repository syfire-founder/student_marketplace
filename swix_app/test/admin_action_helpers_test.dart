import 'package:flutter_test/flutter_test.dart';
import 'package:bluubase/features/auth/presentation/screens/admin_action_helpers.dart';

void main() {
  group('canViewAdminAnalytics', () {
    test('allows Super Admin', () {
      expect(canViewAdminAnalytics('super_admin'), isTrue);
    });

    test('denies School Admin', () {
      expect(canViewAdminAnalytics('school_admin'), isFalse);
    });

    test('denies null role', () {
      expect(canViewAdminAnalytics(null), isFalse);
    });
  });

  group('buildBusinessSuspensionPayload', () {
    test('uses reason for suspension', () {
      expect(
        buildBusinessSuspensionPayload(
          suspend: true,
          reason: '  Policy violation  ',
        ),
        {'reason': 'Policy violation'},
      );
    });

    test('uses unsuspension_reason for unsuspension', () {
      expect(
        buildBusinessSuspensionPayload(
          suspend: false,
          reason: 'Review completed',
        ),
        {'unsuspension_reason': 'Review completed'},
      );
    });

    test('rejects an empty reason', () {
      expect(
        () => buildBusinessSuspensionPayload(suspend: true, reason: '   '),
        throwsArgumentError,
      );
    });

    test('rejects a reason longer than 5,000 characters', () {
      expect(
        () =>
            buildBusinessSuspensionPayload(suspend: false, reason: 'x' * 5001),
        throwsArgumentError,
      );
    });
  });
}
