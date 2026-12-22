import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:bluubase/core/api/api_client.dart';
import 'package:bluubase/core/services/token_storage.dart';
import 'package:bluubase/features/auth/data/auth_repository.dart';

class MemoryTokenStorage extends TokenStorage {
  String? token = 'existing-token';
  bool isAdmin = false;
  String? role;
  int saveCalls = 0;
  int deleteCalls = 0;

  @override
  Future<void> saveToken(
    String value, {
    bool isAdmin = false,
    String? role,
  }) async {
    token = value;
    this.isAdmin = isAdmin;
    this.role = isAdmin ? role : null;
    saveCalls++;
  }

  @override
  Future<String?> getToken() async => token;

  @override
  Future<bool> getIsAdmin() async => isAdmin;

  @override
  Future<String?> getAdminRole() async => role;

  @override
  Future<void> deleteToken() async {
    token = null;
    isAdmin = false;
    role = null;
    deleteCalls++;
  }
}

class FakeHttpAdapter implements HttpClientAdapter {
  int statusCode;
  Map<String, dynamic> responseBody;
  bool simulateNetworkFailure;
  String? authorizationHeader;
  int requestCount = 0;

  FakeHttpAdapter({
    this.statusCode = 200,
    this.responseBody = const {'is_admin': false},
    this.simulateNetworkFailure = false,
  });

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requestCount++;
    authorizationHeader = options.headers['Authorization']?.toString();

    if (simulateNetworkFailure) {
      throw DioException(
        requestOptions: options,
        type: DioExceptionType.connectionError,
        message: 'Simulated network failure',
      );
    }

    return ResponseBody.fromString(
      jsonEncode(responseBody),
      statusCode,
      headers: {
        Headers.contentTypeHeader: ['application/json'],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

void main() {
  late ApiClient apiClient;
  late MemoryTokenStorage storage;
  late FakeHttpAdapter adapter;
  late AuthRepository repository;

  setUp(() {
    apiClient = ApiClient();
    storage = MemoryTokenStorage();
    adapter = FakeHttpAdapter();

    apiClient.dio.httpClientAdapter = adapter;

    repository = AuthRepository(apiClient: apiClient, tokenStorage: storage);
  });

  tearDown(() {
    apiClient.dio.close();
  });

  group('AuthRepository session verification', () {
    test(
      '401 preserves stored credentials and propagates DioException',
      () async {
        adapter.statusCode = 401;

        await expectLater(
          repository.getSession(),
          throwsA(isA<DioException>()),
        );

        expect(storage.token, 'existing-token');
        expect(storage.deleteCalls, 0);
        expect(storage.saveCalls, 0);
      },
    );

    test(
      '403 preserves stored credentials and propagates DioException',
      () async {
        adapter.statusCode = 403;

        await expectLater(
          repository.getSession(),
          throwsA(isA<DioException>()),
        );

        expect(storage.token, 'existing-token');
        expect(storage.deleteCalls, 0);
        expect(storage.saveCalls, 0);
      },
    );

    test('network failure preserves stored credentials', () async {
      adapter.simulateNetworkFailure = true;

      await expectLater(repository.getSession(), throwsA(isA<DioException>()));

      expect(storage.token, 'existing-token');
      expect(storage.deleteCalls, 0);
      expect(storage.saveCalls, 0);
    });

    test(
      'successful regular-user session updates stored role information',
      () async {
        adapter.responseBody = {'is_admin': false, 'role': null};

        final result = await repository.getSession();

        expect(result['is_admin'], false);
        expect(result['role'], isNull);
        expect(storage.token, 'existing-token');
        expect(storage.isAdmin, false);
        expect(storage.role, isNull);
        expect(storage.saveCalls, 1);
        expect(adapter.authorizationHeader, 'Token existing-token');
      },
    );

    test('successful Super Admin session persists the correct role', () async {
      adapter.responseBody = {'is_admin': true, 'role': 'super_admin'};

      final result = await repository.getSession();

      expect(result['is_admin'], true);
      expect(result['role'], 'super_admin');
      expect(storage.token, 'existing-token');
      expect(storage.isAdmin, true);
      expect(storage.role, 'super_admin');
      expect(storage.saveCalls, 1);
    });

    test('successful School Admin session persists the correct role', () async {
      adapter.responseBody = {'is_admin': true, 'role': 'school_admin'};

      final result = await repository.getSession();

      expect(result['is_admin'], true);
      expect(result['role'], 'school_admin');
      expect(storage.isAdmin, true);
      expect(storage.role, 'school_admin');
    });

    test(
      'invalid administrator role is rejected without deleting token',
      () async {
        adapter.responseBody = {'is_admin': true, 'role': 'unknown_admin'};

        await expectLater(
          repository.getSession(),
          throwsA(
            isA<Exception>().having(
              (error) => error.toString(),
              'message',
              contains('invalid role'),
            ),
          ),
        );

        expect(storage.token, 'existing-token');
        expect(storage.deleteCalls, 0);
        expect(storage.saveCalls, 0);
      },
    );

    test('missing stored token prevents an HTTP request', () async {
      storage.token = null;

      await expectLater(repository.getSession(), throwsA(isA<Exception>()));

      expect(adapter.requestCount, 0);
      expect(storage.deleteCalls, 0);
    });
  });
}
