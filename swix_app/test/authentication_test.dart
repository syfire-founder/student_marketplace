import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:bluubase/features/auth/data/auth_repository.dart';
import 'package:bluubase/features/auth/providers/auth_provider.dart';
import 'package:bluubase/features/auth/providers/auth_state_provider.dart';
import 'package:bluubase/core/api/api_client.dart';
import 'package:bluubase/core/services/token_storage.dart';

class FakeAuthRepository extends AuthRepository {
  FakeAuthRepository()
    : super(apiClient: ApiClient(), tokenStorage: const TokenStorage());

  String? token = 'test-token';
  Map<String, dynamic> session = {'is_admin': false, 'role': null};
  Object? sessionError;
  Object? logoutError;
  int sessionCalls = 0;
  int logoutCalls = 0;

  @override
  Future<String?> getStoredToken() async => token;

  @override
  Future<Map<String, dynamic>> getSession() async {
    sessionCalls++;

    if (sessionError != null) {
      throw sessionError!;
    }

    return session;
  }

  @override
  Future<void> logout() async {
    logoutCalls++;

    if (logoutError != null) {
      throw logoutError!;
    }

    token = null;
  }
}

DioException responseError(int statusCode) {
  final request = RequestOptions(path: '/auth/session/');

  return DioException(
    requestOptions: request,
    response: Response(requestOptions: request, statusCode: statusCode),
    type: DioExceptionType.badResponse,
  );
}

DioException networkError() {
  return DioException(
    requestOptions: RequestOptions(path: '/auth/session/'),
    type: DioExceptionType.connectionTimeout,
  );
}

void main() {
  late FakeAuthRepository repository;
  late ProviderContainer container;

  setUp(() {
    repository = FakeAuthRepository();

    container = ProviderContainer(
      overrides: [authRepositoryProvider.overrideWith((ref) => repository)],
    );
  });

  tearDown(() {
    container.dispose();
  });

  AuthState currentState() => container.read(authControllerProvider);

  Future<void> checkAuthentication() {
    return container
        .read(authControllerProvider.notifier)
        .checkAuthentication();
  }

  group('Authentication session verification', () {
    test('no saved token results in unauthenticated state', () async {
      repository.token = null;

      await checkAuthentication();

      expect(currentState().status, AuthStatus.unauthenticated);
      expect(repository.sessionCalls, 0);
      expect(repository.logoutCalls, 0);
    });

    test(
      'valid regular-user session authenticates without admin role',
      () async {
        repository.session = {'is_admin': false, 'role': null};

        await checkAuthentication();

        expect(currentState().status, AuthStatus.authenticated);
        expect(currentState().adminRole, isNull);
        expect(repository.logoutCalls, 0);
      },
    );

    test('valid Super Admin session preserves the correct role', () async {
      repository.session = {'is_admin': true, 'role': 'super_admin'};

      await checkAuthentication();

      expect(currentState().status, AuthStatus.authenticated);
      expect(currentState().adminRole, 'super_admin');
    });

    test('valid School Admin session preserves the correct role', () async {
      repository.session = {'is_admin': true, 'role': 'school_admin'};

      await checkAuthentication();

      expect(currentState().status, AuthStatus.authenticated);
      expect(currentState().adminRole, 'school_admin');
    });

    test('401 logs out and clears the saved token', () async {
      repository.sessionError = responseError(401);

      await checkAuthentication();

      expect(currentState().status, AuthStatus.unauthenticated);
      expect(repository.logoutCalls, 1);
      expect(repository.token, isNull);
    });

    test('401 with failed local logout reports an error', () async {
      repository.sessionError = responseError(401);
      repository.logoutError = Exception('Secure storage unavailable');

      await checkAuthentication();

      expect(currentState().status, AuthStatus.error);
      expect(
        currentState().errorMessage,
        contains('credentials could not be cleared'),
      );
      expect(repository.logoutCalls, 1);
      expect(repository.token, 'test-token');
    });

    test('403 preserves the token and reports an access error', () async {
      repository.sessionError = responseError(403);

      await checkAuthentication();

      expect(currentState().status, AuthStatus.error);
      expect(currentState().errorMessage, contains('access was denied'));
      expect(repository.logoutCalls, 0);
      expect(repository.token, 'test-token');
    });

    test('network failure preserves the token', () async {
      repository.sessionError = networkError();

      await checkAuthentication();

      expect(currentState().status, AuthStatus.error);
      expect(currentState().errorMessage, contains('Check your connection'));
      expect(repository.logoutCalls, 0);
      expect(repository.token, 'test-token');
    });

    test('server error preserves the token', () async {
      repository.sessionError = responseError(500);

      await checkAuthentication();

      expect(currentState().status, AuthStatus.error);
      expect(currentState().errorMessage, contains('Check your connection'));
      expect(repository.logoutCalls, 0);
      expect(repository.token, 'test-token');
    });
  });
}
